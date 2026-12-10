"""What a native plugin may now ask and say: who is here, the community, and
text with colour, hover and click.

A real plugin process with the real SDK, against a WorkerHost whose guardian
is a fake that records what would reach the console. Nothing is mocked on the
plugin's side of the pipe.
"""
import json
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import worker  # noqa: E402
from community import CommunityError  # noqa: E402

worker.HANDSHAKE_TIMEOUT = 8
worker.CALL_TIMEOUT = 5

PLUGIN = textwrap.dedent('''
    import json
    from w4ve_plugin import Plugin

    plugin = Plugin("asker", "1.0.0")

    @plugin.command("!!ask", help="ask the core")
    def ask(source, args):
        try:
            return json.dumps({"ok": getattr(plugin, args[0])()})
        except Exception as exc:
            return json.dumps({"error": str(exc)})

    @plugin.command("!!fancy", help="say a component")
    def fancy(source, args):
        plugin.say([{"text": "smp", "color": "red",
                     "clickEvent": {"action": "run_command", "value": "/server smp"}}],
                   player=args[0] if args else None)
        return "said"

    plugin.run()
''')

MANIFEST = textwrap.dedent('''
    [plugin]
    id = "asker"
    name = "Asker"
    version = "1.0.0"
    protocol = 1

    [run]
    command = ["%s", "main.py"]
''') % sys.executable


class FakeLink:
    def __init__(self):
        self.down = False

    def board(self):
        if self.down:
            raise CommunityError("hub unreachable")
        return {"you": "i_smp", "servers": [{"instance": "i_smp", "name": "smp", "color": "aqua",
                                             "label": "smp", "players": []}]}


class FakeGuardian:
    def __init__(self):
        self.sent = []
        self.community = None
        self.online = [{"name": "TVTvirus", "uuid": "466a0fbd7b87431cab58c1887f577deb", "bot": False},
                       {"name": "gmf_nether", "uuid": "", "bot": True}]
        server = self

        class Proc:
            state = "running"
            ready = True

            def send(self, command):
                server.sent.append(command)
                return True, "sent"
        self.watched = {"server": Proc()}

    def online_players(self):
        return self.online

    def log(self, line):
        pass


class NewCalls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name) / "w4ve" / "plugins" / "asker"
        folder.mkdir(parents=True)
        (folder / "main.py").write_text(PLUGIN)
        (folder / "w4ve.plugin.toml").write_text(MANIFEST)
        self.guardian = FakeGuardian()
        self.host = worker.WorkerHost(Path(temp.name), guardian=self.guardian)
        started, problems = self.host.load(folder.parent)
        self.assertEqual(problems, [])
        self.addCleanup(self.host.stop_all)

    def ask(self, what):
        claimed, lines = self.host.command("!!ask " + what)
        self.assertTrue(claimed)
        return json.loads(lines[0])

    def test_players_is_who_the_console_says_is_here(self):
        self.assertEqual(self.ask("players"), {"ok": self.guardian.online})
        self.guardian.online = None                     # server not running
        self.assertEqual(self.ask("players"), {"ok": None})

    def test_community_is_none_outside_one_and_the_board_inside(self):
        self.assertEqual(self.ask("community"), {"ok": None})
        self.guardian.community = FakeLink()
        self.assertEqual(self.ask("community")["ok"]["you"], "i_smp")
        self.guardian.community.down = True
        self.assertIn("did not answer", self.ask("community")["error"])

    def test_a_component_goes_out_as_one_tellraw(self):
        self.assertEqual(self.host.command("!!fancy TVTvirus")[1], ["said"])
        deadline = time.time() + 5
        while not self.guardian.sent and time.time() < deadline:
            time.sleep(0.05)
        command = self.guardian.sent[-1]
        self.assertTrue(command.startswith("tellraw TVTvirus ["), command)
        self.assertEqual(json.loads(command[len("tellraw TVTvirus "):])[0]["clickEvent"]["value"], "/server smp")

    def test_a_component_to_everybody_and_a_bad_target_is_refused(self):
        self.host.command("!!fancy")
        deadline = time.time() + 5
        while not self.guardian.sent and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.guardian.sent[-1].startswith("tellraw @a ["))
        self.assertFalse(self.host.say("asker", {"text": "x"}, player="@e[type=creeper]"))
        self.assertFalse(self.host.say("asker", {"text": "x"}, player="a b"))


if __name__ == "__main__":
    unittest.main()
