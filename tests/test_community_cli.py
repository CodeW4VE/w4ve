"""`w4ve community invite` on the hub's server and `w4ve join` on the new one.

What is checked: the invite prints the one command to run on the other
machine, joining writes the identity the companion reads and adds the
WaveChat jar for that Minecraft with its hash checked, a server that already
belongs somewhere is left alone, and every refusal says why in words.
The hub is stood in for by W4VE's own authority, so the code really is spent.
"""
import argparse
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import w4ve  # noqa: E402
import pairing  # noqa: E402
from identity import Authority  # noqa: E402
from test_pairing import SPEC  # noqa: E402

HUB = "https://chat.example.test"
DIGEST = "ab" * 32


def call(function, root, **values):
    values = {"dir": str(root), "dry_run": False, "yes": True, **values}
    with contextlib.redirect_stdout(io.StringIO()) as out, \
            contextlib.redirect_stderr(io.StringIO()) as err:
        code = function(argparse.Namespace(**values), None)
    return code, out.getvalue() + err.getvalue()


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class AnInviteAndAJoin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.hub_root = Path(temp.name) / "smp"
        (self.hub_root / "w4ve").mkdir(parents=True)
        (self.hub_root / "w4ve.toml").write_text(
            '[server]\nkind="server"\nmc="1.21"\n\n[settings.wavechat-server]\n'
            'native_chat = true\npublic_url = "%s"\n' % HUB)
        (self.hub_root / "w4ve/state.json").write_text(json.dumps(
            {"pieces": {"wavechat-server": {"version": "1.1.0", "pairing": SPEC}}}))
        pairing.configure(w4ve.Server(self.hub_root), "wavechat-server", SPEC,
                          {"native_chat": True, "public_url": HUB})
        self.authority = Authority(self.hub_root / "w4ve/identity/authority.sqlite3")

        self.new_root = Path(temp.name) / "cmp"
        (self.new_root / "server/mods").mkdir(parents=True)
        (self.new_root / "w4ve").mkdir()
        (self.new_root / "w4ve.toml").write_text('[server]\nkind="server"\nmc="1.21"\ngame_dir="server"\n')
        (self.new_root / "w4ve/state.json").write_text('{"pieces": {}}')
        fabric = mock.patch('sourceprep.ensure_fabric_api', return_value=self.new_root / 'server/mods/fabric-api.jar')
        fabric.start()
        self.addCleanup(fabric.stop)

    def community(self, action="list", name=None, value=None, **extra):
        return call(w4ve.cmd_community, self.hub_root, action=action, name=name, value=value,
                    piece=None, json=False, **extra)

    def test_the_list_shows_each_servers_tag_and_colour(self):
        self.join(self.invite()[0])
        code, out = self.community()
        self.assertIn("[smp] aqua", out)
        self.assertIn("[cmp] light_purple", out)

    def test_colour_and_label_are_changed_by_server_name(self):
        self.join(self.invite()[0])
        self.assertEqual(self.community("color", "cmp", "red")[0], 0)
        self.assertEqual(self.community("label", "cmp", "c")[0], 0)
        self.assertIn("[c] red", self.community()[1])

    def test_a_wrong_colour_or_server_says_what_there_is(self):
        code, out = self.community("color", "smp", "pink")
        self.assertEqual(code, 2)
        self.assertIn("light_purple", out)
        code, out = self.community("color", "nope", "red")
        self.assertEqual(code, 1)
        self.assertIn("the community has smp", out)

    def invite(self, name="cmp"):
        code, out = self.community("invite", name)
        self.assertEqual(code, 0, out)
        return re.search(r"W4-[2-9A-Z]{4}-[2-9A-Z]{4}", out).group(0), out

    def hub(self, request, timeout=20):
        """The hub's /v2/community/join, answered by the real authority."""
        self.assertEqual(request.full_url, HUB + "/v2/community/join")
        body = json.loads(request.data)
        try:
            joined = self.authority.join_server(body["code"])
        except Exception as refused:
            raise w4ve.urllib.error.HTTPError(request.full_url, 403, "Forbidden", {},
                                              io.BytesIO(json.dumps({"detail": str(refused)}).encode()))
        identity = {"schema": 1, "owner": "wavechat-server", "audience": "wavechat",
                    "community": joined["community"], "instance": joined["instance"],
                    "secret": joined["secret"], "public_url": HUB}
        return Response(json.dumps({"name": joined["name"], "identity": identity, "channel": "general",
                                    "companion": HUB + "/dl/latest.json"}).encode())

    def join(self, code, hub=HUB, manifest=None):
        manifest = manifest if manifest is not None else {
            "1.21": {"version": "4.9.0", "url": HUB + "/dl/wavechat-4.9.0+1.21.jar", "sha256": DIGEST}}
        with mock.patch.object(w4ve.urllib.request, "urlopen", side_effect=self.hub), \
                mock.patch.object(w4ve, "fetch", return_value=json.dumps(manifest).encode()), \
                mock.patch.object(w4ve, "download", return_value=(DIGEST, None)) as download:
            result = call(w4ve.cmd_join, self.new_root, hub=hub, code=code)
        return result + (download,)

    # ------------------------------------------------------------- the invite

    def test_the_invite_says_the_one_command_to_run_over_there(self):
        code, out = self.invite()
        self.assertIn(f"w4ve join {HUB} {code}", out)
        self.assertIn("30 minutes", out)

    def test_a_taken_or_untypeable_name_is_refused_in_words(self):
        first = self.community("invite", "smp")
        self.assertEqual(first[0], 1)
        self.assertIn("already has that name", first[1])
        bad = self.community("invite", "My Server")
        self.assertEqual(bad[0], 2)
        self.assertIn("lowercase", bad[1])

    def test_the_list_names_every_server(self):
        self.join(self.invite()[0])
        code, out = self.community()
        self.assertEqual(code, 0, out)
        self.assertIn("2 servers in this community", out)
        self.assertIn("  cmp", out)
        self.assertIn("  smp", out)

    # --------------------------------------------------------------- the join

    def test_joining_keeps_the_identity_and_adds_wavechat(self):
        code, out, download = self.join(self.invite()[0].lower().replace("w4", "W4", 1))
        self.assertEqual(code, 0, out)
        self.assertIn("this server is cmp", out)
        self.assertIn("WaveChat 4.9.0", out)
        identity = json.loads((self.new_root / "server" / w4ve.IDENTITY_FILE).read_text())
        self.assertEqual(identity["public_url"], HUB)
        self.assertNotIn(identity["secret"], out)
        if os.name == "posix":
            self.assertEqual((self.new_root / "server" / w4ve.IDENTITY_FILE).stat().st_mode & 0o777, 0o600)
        url, destination, hashes = download.call_args[0]
        self.assertEqual(destination, self.new_root / "server/mods/wavechat-4.9.0+1.21.jar")
        self.assertEqual(hashes, {"sha256": DIGEST})

    def test_joining_turns_on_receiving_and_publishing(self):
        code, out, _ = self.join(self.invite()[0])
        self.assertEqual(code, 0, out)
        settings = (self.new_root / "server" / w4ve.COMPANION_CONFIG).read_text()
        parsed = json.loads("\n".join(line for line in settings.splitlines() if not line.strip().startswith("//")))
        self.assertEqual(parsed, {"native_relay": True, "native_capture_channel": "general"})
        self.assertIn("WaveChat community channel general (not a Discord channel)", out)

    def test_an_edited_companion_config_keeps_everything_else(self):
        path = self.new_root / "server" / w4ve.COMPANION_CONFIG
        path.parent.mkdir(parents=True)
        path.write_text('{\n  // mine, do not lose\n  "hub": "https://x.test",\n'
                        '  "native_relay": false,\n  "check_replies": true\n}\n')
        self.join(self.invite()[0])
        settings = path.read_text()
        self.assertIn("// mine, do not lose", settings)
        self.assertIn('"native_relay": true', settings)
        self.assertIn('"native_capture_channel": "general"', settings)
        self.assertIn('"check_replies": true', settings)
        self.assertNotIn('"native_relay": false', settings)

    # ------------------------------------------------------------- doctor

    def health(self, root, answer=True):
        return w4ve.community_health(w4ve.Server(root), probe=lambda hub: answer)

    def test_doctor_is_quiet_about_a_healthy_joined_server(self):
        (self.new_root / "server/mods/wavechat-4.9.0+1.21.jar").write_bytes(b"jar")
        self.join(self.invite()[0])
        self.assertEqual(self.health(self.new_root), ([], []))

    def test_doctor_says_when_the_jar_is_missing_or_the_hub_is_silent(self):
        self.join(self.invite()[0], manifest={})
        problems, warnings = self.health(self.new_root, answer="connection refused")
        self.assertTrue(any("no WaveChat jar" in line for line in problems), problems)
        self.assertTrue(any("does not answer (connection refused)" in line for line in warnings), warnings)

    def test_doctor_catches_chat_captured_twice(self):
        (self.hub_root / "server/mods").mkdir(parents=True)
        (self.hub_root / "server/mods/wavechat-4.9.0+1.21.jar").write_bytes(b"jar")
        settings = (self.hub_root / "w4ve.toml").read_text().replace(
            "native_chat = true", "native_chat = true\ncapture_game_chat = true")
        (self.hub_root / "w4ve.toml").write_text(settings)
        problems, _ = self.health(self.hub_root)
        self.assertTrue(any("captured twice" in line for line in problems), problems)

    def test_a_server_outside_any_community_has_nothing_to_report(self):
        self.assertEqual(self.health(self.new_root), ([], []))

    def test_a_bare_hub_address_means_https(self):
        code, out, _ = self.join(self.invite()[0], hub="chat.example.test/")
        self.assertEqual(code, 0, out)
        for step in ('[1/4]', '[2/4]', '[3/4]', '[4/4]'):
            self.assertIn(step, out)
        self.assertIn('Community identity saved', out)

    def test_a_spent_code_says_why_and_writes_nothing(self):
        invite = self.invite()[0]
        self.authority.join_server(invite)
        code, out, download = self.join(invite)
        self.assertEqual(code, 1)
        self.assertIn("the hub said no", out)
        self.assertFalse((self.new_root / "server" / w4ve.IDENTITY_FILE).exists())
        download.assert_not_called()

    def test_a_server_that_already_belongs_somewhere_is_left_alone(self):
        self.join(self.invite()[0])
        code, out, _ = self.join(self.invite("other")[0])
        self.assertEqual(code, 1)
        self.assertIn("already belongs to a community", out)

    def test_a_typo_never_reaches_the_hub(self):
        with mock.patch.object(w4ve.urllib.request, "urlopen") as urlopen:
            code, out = call(w4ve.cmd_join, self.new_root, hub=HUB, code="W4-123")
        self.assertEqual(code, 2)
        self.assertIn("looks like W4-", out)
        urlopen.assert_not_called()

    def test_no_jar_for_this_minecraft_still_joins_and_says_what_to_do(self):
        code, out, download = self.join(self.invite()[0], manifest={"1.21.4": {}})
        self.assertEqual(code, 0, out)
        self.assertIn("no WaveChat for Minecraft 1.21", out)
        self.assertIn("by hand", out)
        download.assert_not_called()

    def test_a_wavechat_jar_already_there_is_not_doubled(self):
        (self.new_root / "server/mods/wavechat-4.8.0+1.21.jar").write_bytes(b"jar")
        code, out, download = self.join(self.invite()[0])
        self.assertEqual(code, 0, out)
        self.assertIn("already in mods/", out)
        download.assert_not_called()


if __name__ == "__main__":
    unittest.main()
