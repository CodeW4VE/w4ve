"""`w4ve doctor --report`: one file to hand over, with nothing in it that must not leave."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]
import report
import w4ve

DISCORD_TOKEN = "MTA" + "x" * 21 + ".GhIjKl." + "y" * 30  # shaped like one, not one
PROOF = "w4ve1.eyJhIjoxfQ.c2lnbmF0dXJl"


class RedactionTests(unittest.TestCase):
    def test_secrets_by_name_in_toml_json_and_env(self):
        text = ('discord_token = "abc123"\n"upload_secret": "s3cr3t",\nAPI_KEY=zzz\n'
                'password: hunter2\npublic_url = "https://chat.example.test"\n')
        out = report.redact(text)
        for secret in ("abc123", "s3cr3t", "zzz", "hunter2"):
            self.assertNotIn(secret, out)
        self.assertIn('discord_token = "<hidden>"', out)
        self.assertIn("https://chat.example.test", out)   # the public address is public

    def test_secrets_by_shape(self):
        text = (f"bot {DISCORD_TOKEN} logged in\nproof {PROOF}\nAuthorization: Bearer abc.def\n"
                "hook https://discord.com/api/webhooks/123/abcdef\nurl https://ana:pw@host.example/x\n")
        out = report.redact(text)
        for secret in (DISCORD_TOKEN, PROOF, "abc.def", "webhooks/123", "ana:pw"):
            self.assertNotIn(secret, out)
        self.assertIn("https://<hidden>@host.example/x", out)

    def test_players_ips_and_chat_stay_home(self):
        log = ("[12:00:01] [Server thread/INFO]: Ana[/203.0.113.7:51234] logged in with entity id 41 at (1.5, 64.0, 2.5)\n"
               "[12:00:02] [Server thread/INFO]: <Ana> my address is on the sign\n"
               "[12:00:03] [Server thread/INFO]: [Not Secure] <Bea> hola\n"
               "[12:00:04] [Server thread/INFO]: Ana whispers to you: the code is 1234\n"
               "[12:00:05] [Server thread/INFO]: Starting Minecraft server on 0.0.0.0:25565\n"
               "[12:00:06] [Server thread/INFO]: RCON running on 127.0.0.1:25575 2a01:4f9:4a:3209::2\n")
        out = report.redact_log(log)
        self.assertNotIn("203.0.113.7", out)
        self.assertIn("Ana[/<ip>:51234] logged in with entity id 41", out)   # who, not where from
        self.assertNotIn("my address", out)
        self.assertIn("<Ana> [chat hidden]", out)
        self.assertIn("[Not Secure] <Bea> [chat hidden]", out)
        self.assertNotIn("the code is", out)
        self.assertTrue(out.startswith("[12:00:01] [Server thread/INFO]"))   # times are not IPs
        self.assertIn("[private message hidden]", out)
        self.assertIn("0.0.0.0:25565", out)
        self.assertIn("127.0.0.1:25575", out)
        self.assertNotIn("2a01:4f9", out)


class ReportCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "w4ve.toml").write_text(
            '[server]\nkind="server"\nmc="1.21"\ngame_dir="."\n\n[settings.wavechat-server]\n'
            'public_url = "http://203.0.113.7"\nupload_secret = "do-not-leak"\n')
        (self.root / "w4ve").mkdir()
        (self.root / "w4ve/secrets.json").write_text('{"wavechat-server": {"discord_token": "%s"}}' % DISCORD_TOKEN)
        (self.root / "w4ve/run").mkdir()
        (self.root / "w4ve/run/journal.log").write_text("guardian started\nMinecraft exited with code 1\n")
        (self.root / "w4ve/run/wavechat-hub.console.log").write_text(
            "[wavechat] problem: [HTTPS-NEEDED] community chat needs an https:// public address\n"
            f"logged in to Discord as bot with {DISCORD_TOKEN}\n")
        (self.root / "logs").mkdir()
        (self.root / "logs/latest.log").write_text(
            "\n".join(f"[12:00:{i % 60:02d}] [Server thread/INFO]: line {i}" for i in range(400))
            + "\n[12:01:00] [Server thread/INFO]: <Ana> secret plans\n"
            "[12:01:01] [Server thread/ERROR]: Ana[/198.51.100.9:4000] lost connection\n")

    def run_report(self, *extra):
        out, err = StringIO(), StringIO()
        args = SimpleNamespace(dir=str(self.root), report="", offline=True, json=False, fix=False,
                               dry_run=False, yes=True)
        for key, value in extra:
            setattr(args, key, value)
        with redirect_stdout(out), redirect_stderr(err):
            code = w4ve.cmd_doctor(args, {"pieces": {}})
        return code, out.getvalue(), err.getvalue()

    def written(self):
        found = list(self.root.glob("w4ve-report-*.txt"))
        self.assertEqual(len(found), 1, found)
        return found[0]

    def test_one_file_with_what_a_helper_asks_first(self):
        code, out, _ = self.run_report()
        self.assertEqual(code, 0)
        path = self.written()
        text = path.read_text()
        self.assertIn(str(path), out)
        self.assertIn("nothing was sent anywhere", out)
        for section in ("== doctor ==", "== status ==", "== w4ve.toml ==", "== java -version ==",
                        "== W4VE guardian journal", "== service wavechat-hub", "== Minecraft (logs/latest.log)"):
            self.assertIn(section, text)
        self.assertIn("[HTTPS-NEEDED]", text)                 # the doctor's coded finding is there
        self.assertIn("Minecraft exited with code 1", text)
        self.assertIn("lost connection", text)
        self.assertNotIn("line 100\n", text)                  # only the last lines of a long log
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_nothing_that_must_not_leave_does(self):
        self.run_report()
        text = self.written().read_text()
        for secret in ("do-not-leak", DISCORD_TOKEN, "secret plans", "198.51.100.9"):
            self.assertNotIn(secret, text)
        self.assertIn("w4ve/secrets.json is never included", text)
        self.assertIn("http://203.0.113.7", text)             # the address the admin chose is the point

    def test_dash_prints_and_dry_run_writes_nothing(self):
        code, out, _ = self.run_report(("report", "-"))
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("W4VE report"))
        self.assertEqual(list(self.root.glob("w4ve-report-*.txt")), [])
        code, out, _ = self.run_report(("dry_run", True))
        self.assertIn("nothing written", out)
        self.assertEqual(list(self.root.glob("w4ve-report-*.txt")), [])

    def test_a_huge_log_does_not_make_a_huge_report(self):
        text = report.build(w4ve.Server(self.root), "x", {"findings": [{"code": "HTTP-ROUTE", "detail": "x" * 400000}]}, {})
        self.assertLessEqual(len(text.encode()), report.MAX_BYTES + 100)
        self.assertTrue(text.rstrip().endswith("limited to 256 KB)"))


if __name__ == "__main__":
    unittest.main()
