"""`server.logger` has to behave like the `logging.Logger` it is under MCDR.

Found under wings on 7-dic-2026 with PrimeBackup 1.13.1: `'Logger' object has no attribute 'setLevel'` at load,
so `!!pb` never existed. PrimeBackup also asks `isEnabledFor(DEBUG)` on hot paths and adds its own handlers.
"""
import logging
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcdr.host import Logger  # noqa: E402


class FakeHost:
    debug = False

    def __init__(self):
        self.lines = []

    def log(self, line):
        self.lines.append(line)


class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


class LoggerSurface(unittest.TestCase):
    def test_primebackup_pattern(self):
        host = FakeHost()
        log = Logger(host, "prime_backup")
        log.setLevel(logging.INFO)                     # what prime_backup.logger.get() does
        self.assertFalse(log.isEnabledFor(logging.DEBUG))
        self.assertTrue(log.isEnabledFor(logging.INFO))
        log.debug("hidden")
        log.info("task worker heavy: queue size %s current %s", 3, None)
        self.assertEqual(host.lines, ["[prime_backup] [INFO] task worker heavy: queue size 3 current None"])

    def test_debug_level_turns_debug_on(self):
        host = FakeHost()
        log = Logger(host, "p")
        log.setLevel(logging.DEBUG)
        log.debug("now visible")
        self.assertEqual(host.lines, ["[p] [DEBUG] now visible"])

    def test_handlers_get_records(self):
        log = Logger(FakeHost(), "p")
        h = Capture()
        log.addHandler(h)
        log.warning("disk %s%%", 90)
        self.assertEqual([r.getMessage() for r in h.records], ["disk 90%"])
        log.removeHandler(h)
        log.warning("again")
        self.assertEqual(len(h.records), 1)

    def test_default_follows_host_debug(self):
        host = FakeHost()
        log = Logger(host, "p")
        log.debug("off")
        host.debug = True
        log.debug("on")
        self.assertEqual(host.lines, ["[p] [DEBUG] on"])


if __name__ == "__main__":
    unittest.main()
