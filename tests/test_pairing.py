"""Guided local enrollment preserves secrets, policy changes and existing files."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parent)]
import w4ve
import pairing
from identity import Authority
from test_identity import proof

SPEC = {"audience": "wavechat", "enabled_setting": "native_chat", "url_setting": "public_url",
        "consumer_config": "w4ve/service/chat/native.json", "issuer_config": "config/wavechat/w4ve-identity.json",
        "resources": [{"id": "channel:general", "name": "General", "operations": ["chat.read", "chat.publish"]}]}


FAKE_TOKEN = 'MTA' + 'x' * 21 + '.GhIjKl.' + 'y' * 30  # shaped like a Discord token, not one


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "server").mkdir()
        (self.root / "w4ve.toml").write_text('[server]\nkind="server"\ngame_dir="server"\n')
        self.server = w4ve.Server(self.root)
        self.settings = {"native_chat": True, "public_url": "https://chat.example.test"}

    def configure(self):
        return pairing.configure(self.server, "wavechat-server", SPEC, self.settings)

    def test_generates_private_issuer_and_secret_free_consumer_without_copying_ids(self):
        result = self.configure()
        issuer = json.loads(Path(result["issuer_config"]).read_text())
        consumer = json.loads(Path(result["consumer_config"]).read_text())
        self.assertNotIn("secret", consumer)
        self.assertNotIn(issuer["secret"], json.dumps(result))
        self.assertEqual(consumer["community"], issuer["community"])
        self.assertEqual(consumer["instance"], issuer["instance"])
        authority = Authority(self.root / "w4ve/identity/authority.sqlite3")
        now = int(time.time())
        note = proof(issuer["secret"], community=issuer["community"], instance=issuer["instance"],
                     issued=now, expires=now + 100)
        token = authority.create_session(note, "wavechat")["token"]
        self.assertTrue(authority.authorize(token, "wavechat", "channel:general", "chat.publish")["allowed"])
        self.assertFalse(authority.authorize(token, "wavechat", "channel:private", "chat.read")["allowed"])
        if os.name != "nt":
            self.assertEqual(Path(result["issuer_config"]).stat().st_mode & 0o777, 0o600)

    def test_reconfigure_does_not_rotate_secret_invalidate_sessions_or_restore_revoked_grants(self):
        first = self.configure()
        issuer = json.loads(Path(first["issuer_config"]).read_text())
        authority = Authority(self.root / "w4ve/identity/authority.sqlite3")
        now = int(time.time())
        token = authority.create_session(proof(issuer["secret"], community=issuer["community"],
                                                instance=issuer["instance"], issued=now, expires=now + 100),
                                         "wavechat")["token"]
        authority.set_grants(issuer["community"], "wavechat", "channel:general", "*", [])
        revision = authority.inspect(token, "wavechat")["policy_revision"]
        again = self.configure()
        # The first run wrote the files; the same answers again change nothing,
        # so nothing asks Minecraft to restart (20-dic, RESTART-NEEDED).
        self.assertTrue(first.pop("changed"))
        self.assertFalse(again.pop("changed"))
        self.assertEqual(again, first)
        self.assertEqual(json.loads(Path(first["issuer_config"]).read_text()), issuer)
        self.assertEqual(authority.inspect(token, "wavechat")["policy_revision"], revision)
        self.assertFalse(authority.authorize(token, "wavechat", "channel:general", "chat.read")["allowed"])

    def test_disabled_and_unsafe_addresses_do_not_enroll(self):
        self.settings["native_chat"] = False
        self.assertEqual(self.configure(), {"enabled": False})
        self.assertFalse((self.root / "w4ve/identity").exists())
        self.settings["native_chat"] = True
        for address in ("http://example.test", "https://u:p@example.test", "https://example.test/?token=x"):
            self.settings["public_url"] = address
            with self.assertRaises(ValueError):
                self.configure()
            self.assertFalse((self.root / "w4ve/identity").exists())

    def test_another_setup_and_corrupt_config_are_not_overwritten(self):
        first = self.configure()
        path = Path(first["issuer_config"])
        for value in ('{"owner":"another"}', '{broken'):
            path.write_text(value)
            with self.assertRaises(ValueError):
                self.configure()
            self.assertEqual(path.read_text(), value)

    def test_changed_declared_policy_and_disabled_issuer_are_not_automatically_reset(self):
        first = self.configure()
        changed = {**SPEC, "resources": [{"id": "channel:private", "name": "Private", "operations": ["chat.read"]}]}
        with self.assertRaises(ValueError):
            pairing.configure(self.server, "wavechat-server", changed, self.settings)
        issuer = json.loads(Path(first["issuer_config"]).read_text())
        authority = Authority(self.root / "w4ve/identity/authority.sqlite3")
        authority.register_instance(first["community"], first["instance"], issuer["secret"], enabled=False)
        with self.assertRaises(ValueError):
            self.configure()

    def test_cli_configure_writes_pairing_and_never_prints_the_secret(self):
        self.server.state["pieces"]["wavechat-server"] = {
            "version": "1.1.0", "pairing": SPEC,
            "settings": [{"name": "native_chat", "type": "bool", "default": True},
                         {"name": "public_url", "type": "url", "required": True}]}
        self.server.save_state()
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = w4ve.main(["--dir", str(self.root), "configure", "wavechat-server",
                                "--set", "native_chat=true", "--set", "public_url=https://chat.example.test"])
        self.assertEqual(result, 0, err.getvalue())
        issuer = json.loads((self.root / "server/config/wavechat/w4ve-identity.json").read_text())
        self.assertNotIn(issuer["secret"], out.getvalue() + err.getvalue())
        self.assertNotIn(issuer["secret"], (self.root / "w4ve.toml").read_text())
        self.assertIn("are linked", out.getvalue())

    def test_cli_set_with_a_setting_still_missing_says_so_and_does_not_pair(self):
        # Found with a real Discord bot: a token made one more setting
        # necessary, `--set` answered "saved" and pairing silently never ran.
        self.server.state["pieces"]["wavechat-server"] = {
            "version": "1.1.0", "pairing": SPEC,
            "settings": [{"name": "native_chat", "type": "bool", "default": True},
                         {"name": "public_url", "type": "url", "required": True},
                         {"name": "discord_token", "type": "text", "required": False},
                         {"name": "discord_channel", "type": "text", "when": "discord_token"}]}
        self.server.save_state()
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch('discover.discord_me', return_value={'id': 'fixture'}):
            result = w4ve.main(["--dir", str(self.root), "configure", "wavechat-server",
                                "--set", "public_url=https://chat.example.test", "--set", "discord_token=" + FAKE_TOKEN])
        self.assertEqual(result, 1)
        self.assertIn("discord_channel", out.getvalue() + err.getvalue())
        self.assertFalse((self.root / "server/config/wavechat/w4ve-identity.json").exists())

    def test_invalid_paths_and_duplicate_resources_are_refused(self):
        for relative in ("w4ve/../escape.json", "w4ve//bad.json", "w4ve\\bad.json"):
            with self.assertRaises(ValueError):
                pairing.configure(self.server, "wavechat-server", {**SPEC, "consumer_config": relative}, self.settings)
        duplicate = {**SPEC, "resources": SPEC["resources"] * 2}
        with self.assertRaises(ValueError):
            pairing.configure(self.server, "wavechat-server", duplicate, self.settings)

    @unittest.skipIf(os.name == "nt", "Windows symlink privilege is unavailable in this QA environment")
    def test_symlinked_parent_cannot_receive_pairing_files(self):
        (self.root / "w4ve").mkdir()
        target = self.root / "elsewhere"
        target.mkdir()
        (self.root / "w4ve/service").symlink_to(target, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.configure()
        self.assertFalse(list(target.iterdir()))

    def test_cli_dry_run_does_not_create_identity_or_change_settings(self):
        self.server.state["pieces"]["wavechat-server"] = {
            "version": "1.1.0", "pairing": SPEC,
            "settings": [{"name": "native_chat", "type": "bool", "default": True},
                         {"name": "public_url", "type": "url", "required": True}]}
        self.server.save_state()
        original = (self.root / "w4ve.toml").read_bytes()
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            result = w4ve.main(["--dir", str(self.root), "configure", "wavechat-server", "--dry-run"])
        self.assertEqual(result, 0)
        self.assertEqual((self.root / "w4ve.toml").read_bytes(), original)
        self.assertFalse((self.root / "w4ve/identity").exists())


class ServerNameQuestionTests(unittest.TestCase):
    """26-nov: a hub in ~/server showed up as [server]; now it asks, folder as default."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "server"
        (self.root / "server").mkdir(parents=True)
        (self.root / "w4ve.toml").write_text('[server]\nkind="server"\ngame_dir="server"\n')
        self.server = w4ve.Server(self.root)
        settings = {"native_chat": True, "public_url": "https://chat.example.test"}
        self.server.settings_of = lambda pid: settings

    def pair(self, answers, tty=True):
        typed = iter(answers)
        def read_line(prompt, default=None, **kwargs):
            answer = next(typed)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        out, err = StringIO(), StringIO()
        with mock.patch.object(w4ve.sys.stdin, "isatty", return_value=tty), \
                mock.patch.object(w4ve, "read_line", side_effect=read_line), \
                redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(w4ve._configure_pairing(self.server, "wavechat-server", {"pairing": SPEC}), 0)
        identity = json.loads((self.root / "w4ve/service/chat/native.json").read_text())
        return w4ve._current_server_name(self.server, identity), out.getvalue(), err.getvalue()

    # 20-dic, prueba 2: with an http address nothing is paired, so the server
    # mod had no hub to ask and the ops never heard why community chat was off.
    def companion(self):
        path = self.root / "server/config/wavechat/wavechat-server.json"
        if not path.exists():
            return None
        lines = [l for l in path.read_text().splitlines() if not l.strip().startswith("//")]
        return json.loads("\n".join(lines))

    def configure_quietly(self, settings):
        self.server.settings_of = lambda pid: settings
        with mock.patch.object(w4ve.sys.stdin, "isatty", return_value=False), \
                mock.patch.object(w4ve, "read_line", return_value=""), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return w4ve._configure_pairing(self.server, "wavechat-server", {"pairing": SPEC})

    def test_http_leaves_the_mod_the_reason_and_https_clears_it(self):
        self.assertEqual(self.configure_quietly({"native_chat": True, "public_url": "http://203.0.113.7"}), 1)
        said = self.companion()["w4ve_problem"]
        self.assertTrue(said.startswith("[HTTPS-NEEDED] "), said)
        self.assertIn("http://203.0.113.7", said)
        self.assertIn("; fix: w4ve configure wavechat-server --set public_url=https://", said)
        self.assertEqual(self.configure_quietly({"native_chat": True, "public_url": "https://chat.example.test"}), 0)
        self.assertEqual(self.companion()["w4ve_problem"], "")

    def test_turning_community_chat_off_clears_the_reason_and_keeps_the_admins_file(self):
        path = self.root / "server/config/wavechat/wavechat-server.json"
        path.parent.mkdir(parents=True)
        path.write_text('{\n  // mine\n  "hub": "",\n  "check_replies": true\n}\n')
        self.configure_quietly({"native_chat": True, "public_url": "http://203.0.113.7"})
        self.assertIn("HTTPS-NEEDED", self.companion()["w4ve_problem"])
        self.configure_quietly({"native_chat": False, "public_url": "http://203.0.113.7"})
        self.assertEqual(self.companion()["w4ve_problem"], "")
        self.assertIn("// mine", path.read_text())
        self.assertTrue(self.companion()["check_replies"])

    def issuer(self):
        path = self.root / "server/config/wavechat/w4ve-identity.json"
        return json.loads(path.read_text()) if path.exists() else None

    def test_going_back_to_http_takes_the_mods_pairing_away_and_https_brings_the_same_one(self):
        # 20-dic: the mod kept loading the https pairing and relaying to a hub that refused it.
        self.assertEqual(self.configure_quietly({"native_chat": True, "public_url": "https://chat.example.test"}), 0)
        first = self.issuer()
        self.assertIsNotNone(first)
        self.configure_quietly({"native_chat": True, "public_url": "http://203.0.113.7"})
        self.assertIsNone(self.issuer())
        self.assertEqual(self.configure_quietly({"native_chat": True, "public_url": "https://chat.example.test"}), 0)
        self.assertEqual(self.issuer()["secret"], first["secret"])     # no session is lost
        self.assertEqual(self.issuer()["instance"], first["instance"])

    def test_turning_community_chat_off_takes_the_pairing_away(self):
        self.configure_quietly({"native_chat": True, "public_url": "https://chat.example.test"})
        self.configure_quietly({"native_chat": False, "public_url": "https://chat.example.test"})
        self.assertIsNone(self.issuer())

    def test_a_pairing_from_w4ve_join_is_never_taken_away(self):
        self.configure_quietly({"native_chat": True, "public_url": "https://chat.example.test"})
        path = self.root / "server/config/wavechat/w4ve-identity.json"
        joined = {**self.issuer(), "community": "c_" + "1" * 32, "instance": "i_" + "2" * 32,
                  "public_url": "https://other-hub.example.test"}
        path.write_text(json.dumps(joined))
        self.configure_quietly({"native_chat": True, "public_url": "http://203.0.113.7"})
        self.assertEqual(self.issuer(), joined)

    def test_no_local_authority_means_nothing_is_taken_away(self):
        path = self.root / "server/config/wavechat/w4ve-identity.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"schema": 1, "owner": "wavechat-server", "community": "c_x", "instance": "i_x"}))
        self.configure_quietly({"native_chat": True, "public_url": "http://203.0.113.7"})
        self.assertTrue(path.exists())

    def test_a_server_that_never_had_a_problem_gets_no_new_file(self):
        self.assertEqual(self.configure_quietly({"native_chat": True, "public_url": "https://chat.example.test"}), 0)
        self.assertIsNone(self.companion())

    def test_a_generic_folder_name_is_asked_and_saved(self):
        name, out, err = self.pair(["Mal Nombre!", "survival"])
        self.assertEqual(name, "survival")
        self.assertIn("[server]", out)
        self.assertIn("lowercase", err)          # the bad answer was refused, then asked again
        self.assertIn("[survival]", out)
        self.assertNotIn("w4ve community label", out)

    def test_enter_keeps_the_folder_name_and_says_how_to_change_it(self):
        name, out, err = self.pair([""])
        self.assertEqual(name, "server")
        self.assertIn("w4ve community label server", out)

    def test_esc_and_no_terminal_keep_the_folder_name(self):
        self.assertEqual(self.pair([w4ve.GoBack()])[0], "server")
        name, out, err = self.pair([], tty=False)
        self.assertEqual(name, "server")
        self.assertIn("w4ve community label server", out)

    def test_a_name_another_server_has_is_refused(self):
        # The hub is paired once (keeps "server"), then a second server joins as "cmp".
        self.assertEqual(self.pair([""])[0], "server")
        authority = Authority(self.root / "w4ve/identity/authority.sqlite3")
        authority.join_server(authority.invite_server("wavechat-server", "cmp")["code"])
        name, out, err = self.pair(["cmp", "creative"])
        self.assertEqual(name, "creative")
        self.assertIn("already called cmp", err)

    def test_a_folder_with_a_real_name_is_not_asked(self):
        root = Path(self.temp.name) / "smp"
        (root / "server").mkdir(parents=True)
        (root / "w4ve.toml").write_text('[server]\nkind="server"\ngame_dir="server"\n')
        self.server = w4ve.Server(root)
        settings = {"native_chat": True, "public_url": "https://chat.example.test"}
        self.server.settings_of = lambda pid: settings
        self.root = root
        name, out, err = self.pair([])       # any question would hit StopIteration
        self.assertEqual(name, "smp")


if __name__ == "__main__":
    unittest.main()
