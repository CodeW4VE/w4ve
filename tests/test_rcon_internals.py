"""MultiRconAPI 2.0.x subclasses RconConnection and reaches into MCDR's internals: `command_lock` and `socket`.

Found under wings on 7-dic-2026 with the real plugin from the plugins server:
`AttributeError: 'Rcon' object has no attribute 'command_lock'` at startup. Version 1.0.0, the one measured in
August, used neither, so the ensayo never saw it.
"""
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcdr.rcon_api import RconConnection  # noqa: E402


class Rcon(RconConnection):
    """What MultiRconAPI-V2.0.1 does, line for line where it matters."""

    def safe_connect(self):
        try:
            return self.connect()
        except OSError:
            self.disconnect()
            return False

    def safe_command(self, command, max_retry_time=5):
        if max_retry_time <= 0:
            return None
        with self.command_lock:
            if self.socket is None and not self.safe_connect():
                return None
            return self.send_command(command=command, max_retry_time=min(2, max_retry_time))


class RconInternals(unittest.TestCase):
    def test_subclass_with_mcdr_internals_does_not_crash(self):
        r = Rcon(address="127.0.0.1", port=1, password="x")
        self.assertIsNone(r.socket)                 # disconnected, like MCDR
        self.assertIsNone(r.safe_command("list"))   # nobody listening: None, not AttributeError

    def test_command_lock_is_reentrant(self):
        r = Rcon(address="127.0.0.1", port=1, password="x")
        # The plugin holds the lock and then calls send_command, which takes it again.
        with r.command_lock:
            self.assertIsNone(r.send_command("list", max_retry_time=1))

    def test_one_command_at_a_time(self):
        r = RconConnection(address="127.0.0.1", port=1, password="x")
        self.assertIsInstance(r.command_lock, type(threading.RLock()))


if __name__ == "__main__":
    unittest.main()
