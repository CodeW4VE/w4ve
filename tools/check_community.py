"""Inside an isolated QA container: two real Fabric servers, one community.

smp is set up the way an operator sets up the first server (WaveChat installed
and paired, hub next to it). cmp is a second folder that only ever gets
`w4ve join <hub> <code>`, with the code from `w4ve community invite cmp` on
smp. Then two vanilla TCP players, one on each, check that chat crosses both
ways with the server's name on it, is not echoed back, and that
`/chat smp off|on` hides and shows it for that player alone.

Only /qa/work is written. Inputs are copies in /qa/inputs, never production.
The caller provides a network-none container and runs community_actors.cjs in
it after ready.signal.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.request
import uuid
import zipfile

ROOT = Path("/qa/work")
INPUTS = Path("/qa/inputs")
# With QA_PROXY=nginx the hub speaks plain HTTP on 8792 and a real nginx,
# configured only by what `w4ve http nginx` writes, is the public side on 8443:
# a route the package forgot to publish is a 404 here, as it would be live.
PROXY = os.environ.get("QA_PROXY", "")
HUB = "https://localhost:8443" if PROXY == "nginx" else "https://localhost:8792"
NGINX_CONF = """worker_processes 1;
pid /tmp/nginx.pid;
error_log /dev/stderr warn;
events {}
http {
    access_log off;
    client_body_temp_path /tmp/body; proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi; uwsgi_temp_path /tmp/uwsgi; scgi_temp_path /tmp/scgi;
    types { application/json json; application/java-archive jar; image/png png; }
    server {
        listen 127.0.0.1:8443 ssl;
        ssl_certificate /qa/inputs/qa-tls.crt;
        ssl_certificate_key /qa/inputs/qa-tls.key;
        include /qa/work/w4ve-http.conf;
    }
}
"""


def wait_for(check, processes, seconds=60, what="condition"):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            raise AssertionError("a guardian exited while waiting for " + what)
        try:
            value = check()
            if value:
                return value
        except (OSError, ValueError):
            pass
        time.sleep(.2)
    raise AssertionError("timed out waiting for " + what)


def offline_uuid(name):
    return uuid.UUID(bytes=hashlib.md5(b"OfflinePlayer:" + name.encode()).digest(), version=3).hex


def unpack_game(game, port):
    game.mkdir(parents=True)
    with zipfile.ZipFile(INPUTS / "game.zip") as packed:
        for member in packed.infolist():
            path = PurePosixPath(member.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in member.filename:
                raise ValueError("invalid QA game archive")
        packed.extractall(game)
    (game / "mods").mkdir(exist_ok=True)
    shutil.copyfile(INPUTS / "fabric-api.jar", game / "mods/fabric-api.jar")
    # Offline accounts in a network-none container only.
    properties = {
        "server-ip": "127.0.0.1", "server-port": str(port), "online-mode": "false",
        "white-list": "false", "enforce-secure-profile": "false", "enable-rcon": "false",
        "enable-query": "false", "level-name": "qa-world", "level-type": "minecraft:flat",
        "view-distance": "2", "simulation-distance": "2", "max-players": "3",
        "allow-nether": "false", "generate-structures": "false", "spawn-protection": "0",
        "generator-settings": json.dumps({"layers": [{"height": 1, "block": "minecraft:bedrock"},
            {"height": 2, "block": "minecraft:dirt"}, {"height": 1, "block": "minecraft:grass_block"}],
            "biome": "minecraft:plains", "features": False, "lakes": False}, separators=(",", ":")),
    }
    (game / "server.properties").write_text("".join(k + "=" + v + "\n" for k, v in properties.items()))
    (game / "eula.txt").write_text("# Authorized disposable integration test only.\neula=true\n")
    (game / "whitelist.json").write_text("[]")


def java_start():
    return ["/qa/jre/bin/java", "-Xms256m", "-Xmx900m", "-Duser.home=/tmp",
            "-Djavax.net.ssl.trustStore=/qa/inputs/qa-trust.p12",
            "-Djavax.net.ssl.trustStorePassword=fixture-only",
            "-jar", "fabric-server-launch.jar", "nogui"]


def cli(w4ve, *argv):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        code = w4ve.main(list(argv))
    return code, out.getvalue() + err.getvalue()


def launcher(release, folder, hub):
    script = ROOT / ("launch-" + folder.name + ".py")
    script.write_text(
        "import sys\nsys.path[:0]=" + repr([str(release), str(release / "sdk/client")]) + "\n"
        "import w4ve,runtime\nfrom pathlib import Path\n"
        "g,_=w4ve.runtime_pieces(w4ve.Server(Path(" + repr(str(folder)) + ")),runtime)\n"
        + ("assert 'wavechat-hub' in g.watched\n" if hub else "")
        + "code,message=g.run(); print(message,flush=True); sys.exit(code)\n")
    return script


def main():
    if ROOT.exists():
        raise ValueError("refusing to overwrite a QA workspace")
    ROOT.mkdir(mode=0o700)
    spec = importlib.util.spec_from_file_location("qa_install", INPUTS / "install.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    archive = INPUTS / "w4ve-0.6.0.tar.gz"
    version, _, _ = installer.read_archive(archive)
    installer.install(archive, ROOT / "runtime", ROOT / "bin")
    release = ROOT / "runtime/releases" / version
    sys.path[:0] = [str(release), str(release / "sdk/client")]
    import w4ve
    import package
    os.environ["SSL_CERT_FILE"] = str(INPUTS / "qa-tls.crt")

    # ------------------------------------------------- smp: the first server
    smp = ROOT / "smp"
    unpack_game(smp / "game", 25565)
    shutil.copyfile(INPUTS / "bridge.jar", smp / "game/mods/bridge.jar")
    (smp / "w4ve.toml").write_text(
        'plugins=false\n[server]\nkind="server"\nmc="1.21"\ngame_dir="game"\nflavor="fabric"\n'
        'start=' + json.dumps(java_start()) + '\n[bridge]\nenabled=true\nchat=true\nretention=300\n')
    server = w4ve.Server(smp)
    installation = package.Install(INPUTS / "wavechat-server.w4ve", server)
    actions, problems = installation.plan()
    if problems:
        raise AssertionError("hub package plan failed: " + repr(problems))
    installation.apply(actions)
    installation.commit()
    server.set_setting("wavechat-server", "python_bin", sys.executable)
    # As an operator would: no W4VE chat capture (WaveChat sends the chat
    # itself) and nothing written into the companion's config by hand.
    code, out = cli(w4ve, "--dir", str(smp), "configure", "wavechat-server", "--set", "native_chat=true",
                    "--set", "public_url=" + HUB)
    if code:
        raise AssertionError("pairing smp failed: " + out)
    server = w4ve.Server(smp)
    fields = dict(server.config["services"]["wavechat-hub"])
    if PROXY != "nginx":
        fields["command"] += ["--ssl-keyfile", "/qa/inputs/qa-tls.key", "--ssl-certfile", "/qa/inputs/qa-tls.crt"]
    fields["env"] = {**fields.get("env", {}),
                     "W4VE_DATA_DIR": str(ROOT / "hub-data"), "W4VE_UPLOAD": "false", "W4VE_DM": "false"}
    server.set_service("wavechat-hub", fields, owner="wavechat-server")
    smp_identity = json.loads((smp / "game/config/wavechat/w4ve-identity.json").read_text())
    companion = sorted((smp / "game/mods").glob("wavechat-*.jar"))
    if len(companion) != 1:
        raise AssertionError("the package did not install exactly one companion jar")

    if PROXY == "nginx":
        # Exactly what an operator pastes: nothing added by hand.
        code, out = cli(w4ve, "--dir", str(smp), "http", "nginx", "--out", str(ROOT / "w4ve-http.conf"))
        if code:
            raise AssertionError("w4ve http nginx failed: " + out)
        (ROOT / "nginx.conf").write_text(NGINX_CONF)
        (ROOT / "nginx.signal").write_text("start nginx\n")

    processes = []
    logs = []
    try:
        log = (ROOT / "guardian-smp.log").open("w")
        logs.append(log)
        processes.append(subprocess.Popen([sys.executable, str(launcher(release, smp, True))], stdout=log, stderr=log))
        context = ssl.create_default_context(cafile=str(INPUTS / "qa-tls.crt"))

        def hub_ready():
            # /hello is public on both sides; /ready is for this machine only.
            with urllib.request.urlopen(HUB + "/hello", timeout=2, context=context) as response:
                return response.status == 200 and json.load(response).get("capabilities", {}).get("native_chat") is True
        done = re.compile(r"Done \([0-9.]+s\)!")
        wait_for(lambda: done.search((smp / "game/logs/latest.log").read_text(errors="replace")), processes, 180, "smp to start")
        wait_for(hub_ready, processes, 90, "the hub")

        # --------------------------------------- the invite and the join
        code, out = cli(w4ve, "--dir", str(smp), "community", "invite", "cmp")
        (ROOT / "invite.txt").write_text(out)
        found = re.search(r"W4-[2-9A-Z]{4}-[2-9A-Z]{4}", out)
        if code or not found or ("w4ve join " + HUB + " " + found.group(0)) not in out:
            raise AssertionError("invite did not print the command to run: " + out)
        invite = found.group(0)

        cmp = ROOT / "cmp"
        unpack_game(cmp / "game", 25566)
        # Nothing copied by hand: join takes the jar from the hub's own
        # download list, checksum and all, as it would for a real operator.
        (cmp / "w4ve.toml").write_text(
            'plugins=false\n[server]\nkind="server"\nmc="1.21"\ngame_dir="game"\nflavor="fabric"\n'
            'start=' + json.dumps(java_start()) + '\n')
        (cmp / "w4ve").mkdir()
        (cmp / "w4ve/state.json").write_text('{"pieces": {}}')
        code, out = cli(w4ve, "--dir", str(cmp), "join", HUB, invite)
        (ROOT / "join.txt").write_text(out)
        if code or "this server is cmp" not in out or "(sha256 checked)" not in out:
            raise AssertionError("join failed: " + out)
        cmp_identity = json.loads((cmp / "game/config/wavechat/w4ve-identity.json").read_text())
        if cmp_identity["community"] != smp_identity["community"] or cmp_identity["instance"] == smp_identity["instance"]:
            raise AssertionError("cmp did not join smp's community as its own server")
        if cmp_identity["secret"] in out:
            raise AssertionError("join printed the secret")
        again_code, again = cli(w4ve, "--dir", str(cmp), "join", HUB, invite)
        if again_code != 1 or "already belongs to a community" not in again:
            raise AssertionError("a second join was not refused: " + again)

        log = (ROOT / "guardian-cmp.log").open("w")
        logs.append(log)
        processes.append(subprocess.Popen([sys.executable, str(launcher(release, cmp, False))], stdout=log, stderr=log))
        wait_for(lambda: done.search((cmp / "game/logs/latest.log").read_text(errors="replace")), processes, 180, "cmp to start")
        listed_code, listed = cli(w4ve, "--dir", str(smp), "community")
        if listed_code or "2 servers in this community" not in listed:
            raise AssertionError("community list: " + listed)
        # Both servers, as the doctor sees them: nothing about the community.
        for folder in (smp, cmp):
            problems, warnings = w4ve.community_health(w4ve.Server(folder))
            if problems or warnings:
                raise AssertionError("doctor on %s: %r %r" % (folder.name, problems, warnings))
        (ROOT / "ready.signal").write_text("network-none QA game only\n")

        # ----------------------------------------------- what the players saw
        wait_for(lambda: (ROOT / "actors-done.json").exists(), processes, 200, "the players")
        actors = json.loads((ROOT / "actors-done.json").read_text())
        if actors.get("ok") is not True:
            raise AssertionError("players failed at " + str(actors.get("stage")) + ": " + str(actors.get("error")))

        bob = "minecraft:" + offline_uuid("BridgeQA_B")
        database = sqlite3.connect(ROOT / "hub-data/wavechat-core.sqlite3")
        database.row_factory = sqlite3.Row
        try:
            messages = {row["body"]: dict(row) for row in database.execute("SELECT * FROM core_messages")}
            if messages.get("QA_FROM_CMP", {}).get("origin") != cmp_identity["instance"]:
                raise AssertionError("cmp's chat did not reach the hub as cmp")
            if messages.get("QA_FROM_SMP", {}).get("origin") != smp_identity["instance"]:
                raise AssertionError("smp's chat did not reach the hub as smp")
            if "QA_HIDDEN" not in messages:
                raise AssertionError("the hidden message never reached the hub, so hiding proved nothing")

            def forgotten():
                return database.execute("SELECT COUNT(*) FROM core_session_filters WHERE subject=?",
                                        (bob,)).fetchone()[0] == 0
            wait_for(forgotten, processes, 15, "the hub to forget Bob's until-you-leave choice")
        finally:
            database.close()

        result = {"installed_guardian": version, "real_fabric_servers": 2,
                  "invite_prints_command": "passed", "join_by_code": "passed",
                  "second_join_refused": "passed", "secret_never_printed": "passed",
                  "community_list": "passed", "cmp_to_smp_labeled": actors["steps"]["cmpToSmp"],
                  "smp_to_cmp_labeled": actors["steps"]["smpToCmp"], "no_echo": "passed",
                  "chat_list": "passed", "unknown_server_explained": "passed",
                  "hide_until_leave": "passed", "show_again": "passed",
                  "tag_colours": actors["steps"]["colours"], "off_forever_and_list": "passed",
                  "leave_clears_session_choice": "passed", "doctor_clean_on_both": "passed",
                  "join_and_leave_lines": actors["steps"]["joinLine"] + " / " + actors["steps"]["leaveLine"],
                  "defaults_without_manual_config": "passed",
                  "jar_downloaded_from_the_hub": "passed",
                  "public_side": "nginx from w4ve http" if PROXY == "nginx" else "hub TLS directly",
                  "runtime_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                  "package_sha256": hashlib.sha256((INPUTS / "wavechat-server.w4ve").read_bytes()).hexdigest(),
                  "online_auth_and_modded_clients": "not tested"}
        (ROOT / "result.json").write_text(json.dumps(result, sort_keys=True, indent=2))
        print(json.dumps(result, sort_keys=True), flush=True)
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
        for process in reversed(processes):
            try:
                process.wait(timeout=90)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        for log in logs:
            log.close()


if __name__ == "__main__":
    main()
