"""Tests for `w4ve migrate mcdr`: the cutover document, as a command.

Three rules are what make the move safe to try, and they are what is checked
here before anything else: a cutover with MCDR still running is refused, no
file of MCDR's is moved, rewritten or deleted at any step, and going back is
starting MCDR again. The rest is that each step says where you are and what
comes next.
"""

import argparse
import contextlib
import hashlib
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import w4ve  # noqa: E402

PLUGIN = "PLUGIN_METADATA = {'id': 'hello', 'version': '1.0.0'}\n"


def run(step, root, **extra):
    values = dict(dir=str(root), source="mcdr", step=step, load=False,
                  dry_run=False, yes=True, index=None)
    values.update(extra)
    with contextlib.redirect_stdout(io.StringIO()) as out, \
            contextlib.redirect_stderr(io.StringIO()) as err:
        code = w4ve.cmd_migrate(argparse.Namespace(**values), None)
    return code, out.getvalue() + err.getvalue()


def fingerprint(root):
    """Every file MCDR owns, with its hash, to prove nobody touched them."""
    owned = [root / "config.yml", root / "permission.yml"]
    owned += sorted((root / "plugins").rglob("*")) + sorted((root / "server").rglob("*"))
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in owned if p.is_file()}


class AnMcdrServer(unittest.TestCase):

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="w4ve-migrate-"))
        (self.root / "server").mkdir()
        (self.root / "server" / "server.jar").write_bytes(b"jar")
        (self.root / "server" / "server.properties").write_text("enable-rcon=false\n")
        (self.root / "plugins").mkdir()
        (self.root / "plugins" / "hello.py").write_text(PLUGIN)
        # A real .pyz, because a broken one is a blocker and inspect is right
        # to say so; the name is what tells the plan which backup to suggest.
        with zipfile.ZipFile(self.root / "plugins" / "PrimeBackup-v1.13.1.pyz", "w") as pyz:
            pyz.writestr("mcdreforged.plugin.json",
                         '{"id": "prime_backup", "version": "1.13.1"}')
            pyz.writestr("prime_backup/__init__.py", "")
        (self.root / "config.yml").write_text(
            "working_directory: server\n"
            "start_command: java -Xms4G -Xmx4G -jar server.jar nogui\n")
        (self.root / "permission.yml").write_text(
            "default_level: user\nowner:\n- TVTvirus\nadmin: []\nhelper: []\n")
        self.before = fingerprint(self.root)
        # These tests never see a real MCDR; the refusal test says when there is one.
        patcher = mock.patch.object(w4ve, "mcdr_processes", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def assertMcdrUntouched(self):
        self.assertEqual(fingerprint(self.root), self.before,
                         "a file of MCDR's changed")


class Plan(AnMcdrServer):

    def test_the_plan_names_every_step_and_the_way_back(self):
        code, out = run("plan", self.root)
        self.assertEqual(code, 0)
        for words in ("!!pb make before-w4ve", "migrate mcdr cutover", "w4ve run",
                      "migrate mcdr verify", "Going back"):
            self.assertIn(words, out)
        self.assertEqual(w4ve.migration_state(self.root)["phase"], "planned")
        self.assertMcdrUntouched()

    def test_the_command_mcdr_was_started_with_is_remembered(self):
        with mock.patch.object(w4ve, "mcdr_processes",
                               return_value=[(42, "python3 -m mcdreforged")]):
            run("plan", self.root)
        self.assertEqual(w4ve.migration_state(self.root)["mcdr_command"],
                         "python3 -m mcdreforged")

    def test_without_mcdr_there_is_nothing_to_move(self):
        (self.root / "config.yml").unlink()
        code, out = run("plan", self.root)
        self.assertEqual(code, 1)
        self.assertIn("w4ve init", out)


class Cutover(AnMcdrServer):

    def test_two_wrappers_on_one_server_are_refused(self):
        with mock.patch.object(w4ve, "mcdr_processes",
                               return_value=[(42, "python3 -m mcdreforged")]):
            code, out = run("cutover", self.root)
        self.assertEqual(code, 1)
        self.assertIn("pid 42", out)
        self.assertFalse((self.root / "w4ve.toml").exists())

    def test_a_blocker_stops_it_before_anything_is_written(self):
        (self.root / "config.yml").write_text("working_directory: nowhere\n")
        self.before = fingerprint(self.root)
        code, out = run("cutover", self.root)
        self.assertEqual(code, 1)
        self.assertFalse((self.root / "w4ve.toml").exists())
        self.assertFalse((self.root / "w4ve").exists())

    def test_dry_run_writes_nothing(self):
        code, out = run("cutover", self.root, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertFalse((self.root / "w4ve.toml").exists())
        self.assertFalse((self.root / "w4ve").exists())

    def test_the_cutover_writes_w4ve_and_leaves_mcdr_alone(self):
        code, out = run("cutover", self.root)
        self.assertEqual(code, 0, out)
        text = (self.root / "w4ve.toml").read_text()
        self.assertIn('game_dir = "server"', text)
        self.assertIn("java -Xms4G -Xmx4G -jar server.jar nogui", text)
        state = w4ve.migration_state(self.root)
        self.assertEqual(state["phase"], "cutover")
        snapshot = self.root / state["snapshot"]
        self.assertEqual((snapshot / "config.yml").read_text(),
                         (self.root / "config.yml").read_text())
        self.assertTrue((snapshot / "permission.yml").is_file())
        self.assertMcdrUntouched()
        self.assertIn("w4ve run", out)


class InspectAfterCutover(AnMcdrServer):

    def test_inspect_still_works_once_w4ve_toml_exists(self):
        # It compared against an attribute that no longer existed, and only
        # blew up on the second inspect: the one after the cutover.
        run("cutover", self.root)
        code, out = run("inspect", self.root)
        self.assertEqual(code, 0, out)
        self.assertIn("w4ve.toml already agrees", out)


class Rollback(AnMcdrServer):

    def test_going_back_with_no_guardian_only_says_how(self):
        run("plan", self.root)
        run("cutover", self.root)
        code, out = run("rollback", self.root)
        self.assertEqual(code, 0, out)
        self.assertIn("python3 -m mcdreforged", out)
        self.assertEqual(w4ve.migration_state(self.root)["phase"], "rolled_back")
        self.assertMcdrUntouched()

    def test_status_tells_the_story(self):
        run("plan", self.root)
        run("cutover", self.root)
        code, out = run("status", self.root)
        self.assertEqual(code, 0)
        self.assertIn("cutover", out)
        self.assertIn("plan shown", out)
        self.assertIn("next: w4ve run", out)


def found(plugin_id, problems=()):
    """A plugin as MCDR's report sees it on disk."""
    return mock.Mock(id=plugin_id, problems=list(problems))


class Verify(AnMcdrServer):

    def guardian(self, status):
        client = mock.Mock()
        client.connected.return_value = status is not None
        client.call.return_value = status
        rt = mock.Mock()
        rt.Client.return_value = client
        return mock.patch.object(w4ve, "need_runtime", return_value=rt)

    def test_a_server_that_is_up_with_its_plugins_passes(self):
        run("cutover", self.root)
        live = {"ok": True,
                "processes": [{"name": "server", "state": "running", "ready": True}],
                "plugins": {"loaded": ["hello", "prime_backup"], "problems": []}}
        with self.guardian(live), \
                mock.patch.object(w4ve, "mcdr_module") as mcdr:
            mcdr.return_value.report.return_value = {"plugins": [found("hello"), found("prime_backup")]}
            code, out = run("verify", self.root)
        self.assertEqual(code, 0, out)
        self.assertIn("1 owner or admin", out)
        self.assertEqual(w4ve.migration_state(self.root)["phase"], "verified")

    def test_no_guardian_fails_and_says_to_run_it(self):
        run("cutover", self.root)
        with self.guardian(None):
            code, out = run("verify", self.root)
        self.assertEqual(code, 1)
        self.assertIn("w4ve run", out)

    def test_a_plugin_that_did_not_load_fails_it(self):
        run("cutover", self.root)
        live = {"ok": True,
                "processes": [{"name": "server", "state": "running", "ready": True}],
                "plugins": {"loaded": ["hello"], "problems": ["prime_backup: boom"]}}
        with self.guardian(live), \
                mock.patch.object(w4ve, "mcdr_module") as mcdr:
            mcdr.return_value.report.return_value = {"plugins": [found("hello"), found("prime_backup")]}
            code, out = run("verify", self.root)
        self.assertEqual(code, 1)
        self.assertIn("prime_backup: boom", out)

    def up(self, loaded):
        return {"ok": True, "processes": [{"name": "server", "state": "running", "ready": True}],
                "plugins": {"loaded": loaded, "problems": []}}

    def test_the_same_count_with_a_different_plugin_fails(self):
        # Found by review: one missing and one extra added up to "2 of 2".
        run("cutover", self.root)
        with self.guardian(self.up(["hello", "something_else"])),                 mock.patch.object(w4ve, "mcdr_module") as mcdr:
            mcdr.return_value.report.return_value = {"plugins": [found("hello"), found("prime_backup")]}
            code, out = run("verify", self.root)
        self.assertEqual(code, 1)
        self.assertIn("missing: prime_backup", out)

    def test_a_plugin_broken_on_disk_is_not_expected(self):
        run("cutover", self.root)
        with self.guardian(self.up(["hello"])),                 mock.patch.object(w4ve, "mcdr_module") as mcdr:
            mcdr.return_value.report.return_value = {
                "plugins": [found("hello"), found("prime_backup", ["needs blake3"])]}
            code, out = run("verify", self.root)
        self.assertEqual(code, 0, out)

    def test_a_community_without_named_staff_still_verifies(self):
        (self.root / "permission.yml").write_text("default_level: user\nowner: []\nadmin: []\n")
        run("cutover", self.root)
        with self.guardian(self.up(["hello", "prime_backup"])),                 mock.patch.object(w4ve, "mcdr_module") as mcdr:
            mcdr.return_value.report.return_value = {"plugins": [found("hello"), found("prime_backup")]}
            code, out = run("verify", self.root)
        self.assertEqual(code, 0, out)
        self.assertIn("nobody named as owner or admin", out)


if __name__ == "__main__":
    unittest.main()
