"""Tests for `w4ve backup`: snapshots that are worth something when restored.

The manifesto's rule is that a backup is not valid because its file exists.
What is checked here is what makes one valid: it holds the configuration and
not the world or the run folder, it carries the hash of every file and
`verify` notices when anything changed, a restore shows its plan, keeps what
is there now so it can be undone, never deletes a file and never writes over
a running server's config. The world is the backup plugin's job, and asking
for it without one says so instead of pretending.
"""

import argparse
import contextlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import w4ve  # noqa: E402


def run(root, action=None, ident=None, **extra):
    values = dict(dir=str(root), action=action, id=ident, world=False, note=None,
                  json=False, dry_run=False, yes=True)
    values.update(extra)
    with contextlib.redirect_stdout(io.StringIO()) as out, \
            contextlib.redirect_stderr(io.StringIO()) as err:
        code = w4ve.cmd_backup(argparse.Namespace(**values), None)
    return code, out.getvalue() + err.getvalue()


class AServer(unittest.TestCase):

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="w4ve-backup-"))
        game = self.root / "server"
        (game / "config").mkdir(parents=True)
        (game / "world" / "region").mkdir(parents=True)
        (game / "logs").mkdir()
        (self.root / "w4ve" / "run").mkdir(parents=True)
        (self.root / "w4ve.toml").write_text(
            '[server]\nkind = "server"\nmc = "1.21"\ngame_dir = "server"\n\n[pieces]\n')
        (self.root / "w4ve" / "state.json").write_text('{"pieces": {}}')
        (self.root / "w4ve" / "secrets.json").write_text('{"token": "s3cret"}')
        (self.root / "w4ve" / "run" / "guardian.sock").write_text("")
        (self.root / "permission.yml").write_text("owner:\n- TVTvirus\n")
        (game / "server.properties").write_text("motd=hello\n")
        (game / "whitelist.json").write_text("[]")
        (game / "config" / "carpet.conf").write_text("x=1\n")
        (game / "world" / "level.dat").write_bytes(b"world")
        (game / "logs" / "latest.log").write_text("log")
        # Nothing here runs a guardian; the test that needs one says so.
        patcher = mock.patch.object(w4ve, "server_running_under_guardian",
                                    return_value=(None, False))
        patcher.start()
        self.addCleanup(patcher.stop)

    def snapshot(self, **extra):
        code, out = run(self.root, "now", **extra)
        self.assertEqual(code, 0, out)
        return sorted(w4ve.list_backups(self.root), key=lambda r: r["created"])[-1]


class WhatASnapshotHolds(AServer):

    def test_the_config_is_in_and_the_world_is_not(self):
        record = self.snapshot()
        files = set(record["files"])
        for wanted in ("w4ve.toml", "w4ve/state.json", "w4ve/secrets.json",
                       "permission.yml", "server/server.properties",
                       "server/whitelist.json", "server/config/carpet.conf"):
            self.assertIn(wanted, files)
        for unwanted in ("server/world/level.dat", "server/logs/latest.log",
                         "w4ve/run/guardian.sock"):
            self.assertNotIn(unwanted, files)

    def test_it_is_verified_when_it_is_taken(self):
        record = self.snapshot()
        self.assertTrue(record["verified"])

    @unittest.skipUnless(hasattr(os, "geteuid"), "file modes are a POSIX thing")
    def test_it_holds_secrets_so_nobody_else_can_read_it(self):
        record = self.snapshot()
        archive = w4ve.backups_dir(self.root) / record["archive"]
        self.assertEqual(archive.stat().st_mode & 0o777, 0o600)

    def test_dry_run_writes_nothing(self):
        code, out = run(self.root, "now", dry_run=True)
        self.assertEqual(code, 0)
        self.assertFalse(w4ve.backups_dir(self.root).exists())
        self.assertIn("server/server.properties", out)

    def test_only_the_newest_are_kept(self):
        with mock.patch.object(w4ve, "BACKUP_KEEP", 3):
            for n in range(5):
                with mock.patch.object(w4ve.time, "strftime",
                                       side_effect=lambda f, *a, n=n: f"2026010{n}-000000"
                                       if f == "%Y%m%d-%H%M%S" else f"2026-01-0{n}T00:00:00"):
                    run(self.root, "now")
        self.assertEqual(len(w4ve.list_backups(self.root)), 3)
        self.assertEqual(len(list(w4ve.backups_dir(self.root).glob("*.tar.gz"))), 3)


class Verify(AServer):

    def test_a_changed_archive_fails(self):
        record = self.snapshot()
        archive = w4ve.backups_dir(self.root) / record["archive"]
        archive.write_bytes(archive.read_bytes() + b"x")
        code, out = run(self.root, "verify", record["id"])
        self.assertEqual(code, 1)
        self.assertIn("changed since it was written", out)

    def test_a_file_that_does_not_match_its_hash_fails(self):
        record = self.snapshot()
        record["files"]["server/server.properties"] = "0" * 64
        record["archive_sha256"] = w4ve.sha256_of(
            w4ve.backups_dir(self.root) / record["archive"])
        w4ve.write_backup_record(self.root, record)
        code, out = run(self.root, "verify", record["id"])
        self.assertEqual(code, 1)
        self.assertIn("does not match its hash", ' '.join(out.split()))


class Restore(AServer):

    def test_a_restore_brings_it_back_and_can_be_undone(self):
        record = self.snapshot()
        properties = self.root / "server" / "server.properties"
        properties.write_text("motd=broken\n")
        (self.root / "server" / "config" / "new.conf").write_text("mine")
        code, out = run(self.root, "restore", record["id"])
        self.assertEqual(code, 0, out)
        self.assertEqual(properties.read_text(), "motd=hello\n")
        self.assertEqual((self.root / "server" / "config" / "new.conf").read_text(), "mine",
                         "a file that is not in the snapshot is left alone")
        before = [r for r in w4ve.list_backups(self.root) if r["kind"] == "pre-restore"]
        self.assertEqual(len(before), 1)
        code, _ = run(self.root, "restore", before[0]["id"])
        self.assertEqual(code, 0)
        self.assertEqual(properties.read_text(), "motd=broken\n")

    def test_restoring_the_oldest_with_retention_full_keeps_it(self):
        # Found by review: the pre-restore snapshot pruned the one being
        # restored before it was opened.
        tick = [0]
        def clock(fmt, *rest):
            # One second per snapshot, so "oldest" means something.
            if fmt == "%Y%m%d-%H%M%S":
                tick[0] += 1
                return "20261022-0000%02d" % tick[0]
            return "2026-10-22T00:00:%02d" % tick[0]
        with mock.patch.object(w4ve, "BACKUP_KEEP", 2), mock.patch.object(w4ve.time, "strftime", clock):
            oldest = self.snapshot()
            self.snapshot()
            properties = self.root / "server" / "server.properties"
            properties.write_text("motd=broken\n")
            code, out = run(self.root, "restore", oldest["id"])
        self.assertEqual(code, 0, out)
        self.assertEqual(properties.read_text(), "motd=hello\n")
        self.assertIn(oldest["id"], [r["id"] for r in w4ve.list_backups(self.root)])

    @unittest.skipUnless(os.name == "posix", "modes and symlinks")
    def test_a_restored_secret_never_passes_through_a_readable_file_or_a_link(self):
        record = self.snapshot()
        secrets = self.root / "w4ve" / "secrets.json"
        secrets.write_text('{"token": "changed"}')
        trap = self.root / "elsewhere.txt"
        trap.write_text("untouched")
        (self.root / "w4ve" / "secrets.json.w4ve-restore").symlink_to(trap)
        modes = []
        real_open = os.open
        def watching(path, flags, mode=0o777, *rest):
            if str(path).endswith(".w4ve-restore"):
                modes.append(mode)
            return real_open(path, flags, mode, *rest)
        with mock.patch.object(w4ve.os, "open", watching):
            code, out = run(self.root, "restore", record["id"])
        self.assertEqual(code, 0, out)
        self.assertEqual(trap.read_text(), "untouched")
        self.assertTrue(modes and all(mode == 0o600 for mode in modes))

    def test_dry_run_shows_the_plan_and_changes_nothing(self):
        record = self.snapshot()
        properties = self.root / "server" / "server.properties"
        properties.write_text("motd=broken\n")
        code, out = run(self.root, "restore", record["id"], dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn("replace  server/server.properties", out)
        self.assertEqual(properties.read_text(), "motd=broken\n")

    def test_a_snapshot_that_does_not_verify_is_not_restored(self):
        record = self.snapshot()
        archive = w4ve.backups_dir(self.root) / record["archive"]
        archive.write_bytes(b"not a tar")
        (self.root / "server" / "server.properties").write_text("motd=broken\n")
        code, out = run(self.root, "restore", record["id"])
        self.assertEqual(code, 1)
        self.assertEqual((self.root / "server" / "server.properties").read_text(),
                         "motd=broken\n")

    def test_a_running_server_is_not_restored_under(self):
        record = self.snapshot()
        (self.root / "server" / "server.properties").write_text("motd=broken\n")
        with mock.patch.object(w4ve, "server_running_under_guardian",
                               return_value=(mock.Mock(), True)):
            code, out = run(self.root, "restore", record["id"])
        self.assertEqual(code, 1)
        self.assertIn("w4ve stop", out)


class TheWorld(AServer):

    def test_without_a_backup_engine_it_says_so(self):
        code, out = run(self.root, "now", world=True)
        self.assertEqual(code, 1)
        self.assertIn("primebackup", out)

    def test_with_primebackup_it_is_asked_through_the_guardian(self):
        (self.root / "plugins").mkdir()
        (self.root / "plugins" / "PrimeBackup-v1.13.1.pyz").write_bytes(b"")
        client = mock.Mock()
        client.call.return_value = {"ok": True, "lines": ["Creating backup"]}
        with mock.patch.object(w4ve, "server_running_under_guardian",
                               return_value=(client, True)):
            code, out = run(self.root, "now", world=True, note="test")
        self.assertEqual(code, 0, out)
        sent = client.call.call_args[0][0]
        self.assertEqual(sent["cmd"], "send")
        self.assertTrue(sent["text"].startswith("!!pb make"))
        self.assertIn("PrimeBackup: Creating backup", out)

    def test_status_names_the_engine_in_json(self):
        self.snapshot()
        code, out = run(self.root, "status", json=True)
        document = json.loads(out)
        self.assertEqual(document["schema"], "w4ve.backup/1")
        self.assertEqual(document["config"]["count"], 1)
        self.assertIsNone(document["world_provider"])


if __name__ == "__main__":
    unittest.main()
