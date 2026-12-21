"""`[schedule] restart`: Minecraft down and up at an hour, only with nobody on.

The rule (20-dic): an empty server restarts at its hour; a server with people
on lets that day go, with no warnings and no kicking, and waits for somebody to
restart it by hand. What is checked here is mostly the second half, because a
scheduled restart that takes a server out from under its players is the one
mistake this feature cannot make.
"""

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import runtime  # noqa: E402
import w4ve  # noqa: E402


class FakeConsole:
    def __init__(self, answer):
        self.answer = answer
        self.closed = False

    def command(self, text):
        assert text == "list"
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def close(self):
        self.closed = True


class FakeServer:
    """Just what `scheduled_restart` touches on a Watched."""

    def __init__(self, answer=None, ours=True):
        self.name = "server"
        self.state = "running"
        self.ready = True
        self.pid = os.getpid()
        self.starttime = None
        self.proc = object() if ours else None
        self.keep_guardian = False
        self.answer = answer
        self.calls = []

    def rcon(self):
        if self.answer is None:
            return None, "no rcon"
        return FakeConsole(self.answer), ""

    def stop(self, grace=None):
        self.calls.append(("stop", self.keep_guardian))
        self.state = "stopped"
        return True, "server stopped"

    def start(self):
        self.calls.append(("start",))
        self.state = "starting"
        return True, "server started"


EMPTY = "There are 0 of a max of 20 players online: "
TWO = "There are 2 of a max of 20 players online: TVTvirus, Hugo"


class ClockCase(unittest.TestCase):

    def test_an_hour_reads_and_nonsense_does_not(self):
        self.assertEqual(runtime.parse_clock("05:00"), (5, 0))
        self.assertEqual(runtime.parse_clock(" 5:30 "), (5, 30))
        for bad in ("25:00", "05:60", "5", "five", "", None):
            self.assertIsNone(runtime.parse_clock(bad), bad)

    def test_one_hour_a_list_and_the_bad_ones_said_apart(self):
        self.assertEqual(runtime.restart_times_from({}), ([], []))
        self.assertEqual(runtime.restart_times_from({"schedule": {"restart": "05:00"}}),
                         ([(5, 0)], []))
        times, bad = runtime.restart_times_from(
            {"schedule": {"restart": ["17:00", "05:00", "05:00", "nope"]}})
        self.assertEqual(times, [(5, 0), (17, 0)])
        self.assertEqual(bad, ["nope"])

    def test_the_next_one_is_today_if_still_ahead_and_tomorrow_if_not(self):
        at = datetime(2026, 12, 20, 4, 0).timestamp()
        self.assertEqual(runtime.next_clock_time([(5, 0)], at),
                         datetime(2026, 12, 20, 5, 0).timestamp())
        at = datetime(2026, 12, 20, 5, 0).timestamp()
        self.assertEqual(runtime.next_clock_time([(5, 0)], at),
                         datetime(2026, 12, 21, 5, 0).timestamp())
        at = datetime(2026, 12, 20, 6, 0).timestamp()
        self.assertEqual(runtime.next_clock_time([(5, 0), (17, 0)], at),
                         datetime(2026, 12, 20, 17, 0).timestamp())

    def test_what_list_answered_becomes_names(self):
        self.assertEqual(runtime.names_from_list(EMPTY), [])
        self.assertEqual(runtime.names_from_list(TWO), ["TVTvirus", "Hugo"])
        self.assertEqual(runtime.names_from_list("There are 3 of a max 20 players online:"),
                         ["3 players"])
        self.assertIsNone(runtime.names_from_list("Unknown command"))
        self.assertIsNone(runtime.names_from_list(None))


class RestartCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="w4ve-schedule-"))
        self.guardian = runtime.Guardian(self.tmp)
        self.guardian.set_restart_schedule([(5, 0)])
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def journal(self):
        return (self.tmp / "w4ve" / "run" / "journal.log").read_text()

    def test_nobody_on_restarts_and_keeps_the_guardian_up(self):
        server = self.guardian.watched["server"] = FakeServer(EMPTY)
        self.assertEqual(self.guardian.scheduled_restart(), "restarted")
        # keep_guardian before the stop: under --exit-with-server the stop
        # alone takes the container down (the !!pb back lesson, 14-dic).
        self.assertEqual(server.calls, [("stop", True), ("start",)])
        self.assertIn("scheduled restart now: nobody on", self.journal())

    def test_people_on_lets_the_day_go_and_touches_nothing(self):
        server = self.guardian.watched["server"] = FakeServer(TWO)
        self.assertEqual(self.guardian.scheduled_restart(), "people")
        self.assertEqual(server.calls, [])
        self.assertIn("2 on (TVTvirus, Hugo)", self.journal())
        self.assertIn("2 on", self.guardian.restart_schedule["last_result"])

    def test_a_bot_counts_as_somebody(self):
        server = self.guardian.watched["server"] = FakeServer(
            "There are 1 of a max of 20 players online: bot_trader")
        self.assertEqual(self.guardian.scheduled_restart(), "people")
        self.assertEqual(server.calls, [])

    def test_not_knowing_who_is_on_is_not_nobody(self):
        # Taken over from another guardian, no RCON: people it never saw log in.
        server = self.guardian.watched["server"] = FakeServer(None, ours=False)
        self.assertEqual(self.guardian.scheduled_restart(), "unknown")
        self.assertEqual(server.calls, [])

    def test_rcon_that_fails_falls_back_to_a_roster_it_can_trust(self):
        from mcdr.info import PlayerTracker
        server = self.guardian.watched["server"] = FakeServer(OSError("refused"))
        self.guardian.roster = PlayerTracker()
        self.guardian.roster.seed_from_list(TWO)
        self.assertEqual(self.guardian.scheduled_restart(), "people")
        self.guardian.roster = PlayerTracker()
        self.assertEqual(self.guardian.scheduled_restart(), "restarted")
        self.assertEqual(server.calls[0], ("stop", True))

    def test_a_server_that_is_down_or_starting_is_left_alone(self):
        server = self.guardian.watched["server"] = FakeServer(EMPTY)
        server.state = "stopped"
        self.assertEqual(self.guardian.scheduled_restart(), "not running")
        server.state, server.ready = "running", False
        self.assertEqual(self.guardian.scheduled_restart(), "starting")
        self.assertEqual(server.calls, [])

    def test_the_hour_fires_once_and_then_points_at_tomorrow(self):
        plan = self.guardian.restart_schedule
        due = plan["next"]
        self.assertFalse(self.guardian._schedule_due(due - 1))
        self.assertTrue(self.guardian._schedule_due(due + 1))
        self.assertFalse(self.guardian._schedule_due(due + 2))
        self.assertAlmostEqual(plan["next"] - due, 86400, delta=3600)

    def test_an_hour_missed_by_far_is_not_done_late(self):
        due = self.guardian.restart_schedule["next"]
        self.assertFalse(self.guardian._schedule_due(due + 3 * 3600))
        self.assertIn("not awake", self.journal())

    def test_the_api_answers_what_is_planned(self):
        answer = self.guardian.handle({"cmd": "schedule"})
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["restart"]["times"], ["05:00"])
        import json
        json.dumps(answer)


class WiringCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="w4ve-schedule-wire-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        root = self.tmp / "root"
        (root / "server" / "mods").mkdir(parents=True)
        (root / "w4ve").mkdir()
        self.toml = root / "w4ve.toml"
        self.write('restart = "05:00"')
        self.root = root

    def write(self, line):
        self.toml.write_text(
            '[server]\nkind = "server"\nmc = "1.21"\ngame_dir = "server"\n\n'
            '[schedule]\n%s\n\n[pieces]\n' % line)

    def test_w4ve_toml_reaches_the_guardian_and_a_reload_changes_it(self):
        guardian = runtime.Guardian(self.root)
        w4ve.apply_schedule(w4ve.Server(self.root), runtime, guardian)
        self.assertEqual(guardian.restart_schedule["times"], ["05:00"])
        self.write('restart = ["04:30", "16:30"]')
        w4ve.apply_schedule(w4ve.Server(self.root), runtime, guardian)
        self.assertEqual(guardian.restart_schedule["times"], ["04:30", "16:30"])

    def test_the_same_hours_again_keep_what_happened_last(self):
        guardian = runtime.Guardian(self.root)
        w4ve.apply_schedule(w4ve.Server(self.root), runtime, guardian)
        guardian.restart_schedule["last_result"] = "skipped: 2 on"
        w4ve.apply_schedule(w4ve.Server(self.root), runtime, guardian)
        self.assertEqual(guardian.restart_schedule["last_result"], "skipped: 2 on")


if __name__ == "__main__":
    unittest.main()
