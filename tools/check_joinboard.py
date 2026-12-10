"""joinboard end to end, every piece real except Minecraft itself.

    real W4VE authority + API          (this repo)
    real hub routes over real HTTP     (../WaveChat-Server, served by uvicorn)
    two community servers              smp (the hub's own) and cmp (joined with a code)
      each: PlayerTracker fed real console lines -> CommunityLink -> the hub
    joinboard on smp                   (../joinboard) as a process under a WorkerHost

What is checked: a person logging in on smp gets one tellraw whose servers
block says who is on cmp (person and bot apart, read off cmp's console) and
on smp; after cmp's player leaves and cmp reports, the board says so; and
when cmp goes quiet past the hub's freshness it reads "unknown".

Needs fastapi, httpx and uvicorn (the hub's own requirements):
    <venv>/bin/python tools/check_joinboard.py
Prints OK or what failed; exit code 0 or 1.
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
W4VE = HERE.parent
HUB = W4VE.parent / "WaveChat-Server"
JOINBOARD = W4VE.parent / "joinboard"
sys.path[:0] = [str(W4VE), str(W4VE / "sdk" / "client"), str(HUB)]
os.environ["PYTHONPATH"] = os.pathsep.join([str(W4VE / "sdk" / "python"), os.environ.get("PYTHONPATH", "")])

import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402

import api  # noqa: E402
import worker  # noqa: E402
from community import CommunityLink  # noqa: E402
from identity import Authority  # noqa: E402
from mcdr.info import PlayerTracker, parse_server_line  # noqa: E402
from w4ve_client import W4VE as Client, Denied as SdkDenied  # noqa: E402
from hub import presence  # noqa: E402
from hub.native import NativeChat  # noqa: E402

P = "[12:00:00] [Server thread/INFO]: "
RESOURCES = [{"id": "channel:global", "name": "Global", "operations": ["read", "send", "react"]}]
failures = []


def check(what, ok, detail=""):
    print(("  ok    " if ok else "  FALLA ") + what + ("" if ok else "  -> %s" % detail))
    if not ok:
        failures.append(what)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Guardian:
    """What WorkerHost needs from W4VE's guardian, with a real tracker and link."""

    def __init__(self):
        self.sent = []
        self.tracker = PlayerTracker()
        self.community = None
        outer = self

        class Proc:
            state, ready = "running", True

            def send(self, command):
                outer.sent.append(command)
                return True, "sent"
        self.watched = {"server": Proc()}

    def online_players(self):
        return self.tracker.players()

    def log(self, line):
        print("        [w4ve] " + line)


def flat(command):
    """The text of a tellraw, every component's text joined."""
    def walk(c):
        if isinstance(c, list):
            return "".join(walk(x) for x in c)
        return c.get("text", "") + "".join(walk(x) for x in c.get("extra", []))
    return walk(json.loads(command.split(" ", 2)[2]))


def main():
    temp = Path(tempfile.mkdtemp(prefix="joinboard-e2e-"))
    try:
        operator = temp / "operator"
        local = Authority(operator / "w4ve/identity/authority.sqlite3")
        smp = local.provision_binding("wavechat-server", "wavechat", RESOURCES)
        community = smp["community"]
        local.name_instance(community, smp["instance"], "smp")
        cmp = local.join_server(local.invite_server("wavechat-server", "cmp")["code"])
        w4ve_api = api.Api(operator, address="127.0.0.1:0")
        ok, message = w4ve_api.start()
        assert ok, message
        address = "127.0.0.1:%d" % w4ve_api.httpd.server_address[1]
        service = Client(address=address, token=w4ve_api.tokens.issue("wavechat", "identity"))
        native = NativeChat(service, community, temp / "chat.sqlite3", (SdkDenied,))
        native.channels = [("global", "Global")]
        port = free_port()
        native.public_url = "http://127.0.0.1:%d" % port
        app = FastAPI()
        app.include_router(native.router)
        app.include_router(native.community_router)
        hub = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=hub.run, daemon=True).start()
        while not hub.started:
            time.sleep(0.05)
        print("-- hub on %s, community %s --" % (native.public_url, community[:8]))

        def identity(server):
            return {"schema": 1, "owner": "wavechat-server", "audience": "wavechat", "community": community,
                    "instance": server["instance"], "secret": server["secret"], "public_url": native.public_url}

        # cmp: only a console and its link to the hub.
        cmp_tracker = PlayerTracker()
        cmp_link = CommunityLink(identity(cmp), cmp_tracker.players, log=lambda line: None)
        for line in ("[12:00:00] [User Authenticator #1/INFO]: UUID of player Alex is 0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",
                     P + "Alex[/10.0.0.9:5555] logged in with entity id 9 at (0, 64, 0)",
                     P + "Alex joined the game (without WaveChat, blame them)",
                     P + "load[local] logged in with entity id 3 at (0, 64, 0)",
                     P + "load joined the game (spawned by Alex)"):
            cmp_tracker.feed(parse_server_line(line))
        check("cmp tells the hub who is on it", cmp_link.publish())

        # smp: joinboard under a WorkerHost, its guardian linked to the hub.
        guardian = Guardian()
        guardian.community = CommunityLink(identity(smp), guardian.online_players, log=lambda line: None)
        root = temp / "smp"
        folder = root / "w4ve" / "plugins" / "joinboard"
        shutil.copytree(JOINBOARD, folder, ignore=shutil.ignore_patterns("tests", ".git", "__pycache__"))
        manifest = (folder / "w4ve.plugin.toml").read_text()
        manifest = manifest.replace('command = ["python3", "main.py"]', 'command = ["%s", "main.py"]' % sys.executable)
        manifest = manifest.replace('community = ""', 'community = "MineWave"').replace("order = []", 'order = ["smp", "cmp"]')
        (folder / "w4ve.plugin.toml").write_text(manifest)
        host = worker.WorkerHost(root, guardian=guardian)
        started, problems = host.load(folder.parent)
        check("joinboard starts under W4VE", started and not problems, problems)

        def joins(line):
            guardian.tracker.feed(parse_server_line(line))
            before = len(guardian.sent)
            host.console_line(line)
            deadline = time.time() + 10
            while len(guardian.sent) == before and time.time() < deadline:
                time.sleep(0.05)
            return guardian.sent[-1] if len(guardian.sent) > before else None

        guardian.community.publish()
        said = joins(P + "TVTvirus[/1.2.3.4:5678] logged in with entity id 1 at (0, 64, 0)")
        check("a person joining smp gets one tellraw", said and said.startswith("tellraw TVTvirus "), said)
        text = flat(said) if said else ""
        print("        " + text.replace("\n", "\n        "))
        check("it welcomes them to MineWave", "TVTvirus, welcome to MineWave!" in text, text)
        check("smp is here, with who the console says", "● smp  TVTvirus" in text, text)
        check("cmp's person and bot, from cmp's own console", "○ cmp  Alex + 1 bot" in text, text)

        cmp_tracker.feed(parse_server_line(P + "Alex left the game"))
        cmp_link.publish()
        guardian.community._board_at = 0.0          # past the plugin-side cache
        claimed, lines = host.command("!!joinboard")
        check("a leave on cmp shows on smp's board", "○ cmp  1 bot" in lines, lines)

        presence_clock = native.presence.clock
        native.presence.clock = lambda: presence_clock() + presence.BOARD_FRESH + 1
        guardian.community._board_at = 0.0
        claimed, lines = host.command("!!joinboard")
        check("a server that went quiet reads unknown", "○ cmp  unknown" in lines, lines)
        host.stop_all()
        hub.should_exit = True
        w4ve_api.stop()
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    print("\n" + ("OK" if not failures else "%d FALLAN: %s" % (len(failures), ", ".join(failures))))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
