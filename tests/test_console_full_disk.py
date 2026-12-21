"""A console file that cannot be written must not stop the reading (21-dic).

The disk filled for three minutes, the guardian's reader thread hit ENOSPC on
server.console.log and quit, and every server froze later, when its stdout
pipe filled with nobody reading it.
"""
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import runtime  # noqa: E402

# Says it is ready, then writes far more than a pipe holds, then a last line.
LOUD = textwrap.dedent("""
    import sys, time
    print('Done (0.1s)! For help, type "help"', flush=True)
    for i in range(6000):
        print('[Server thread/INFO]: line %d ' % i + 'x' * 60, flush=True)
    print('LAST-LINE-REACHED', flush=True)
    for line in sys.stdin:
        if line.strip() == 'stop':
            break
""")


def wait_for(check, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    return None


@unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
class FullDisk(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="w4ve-full-"))
        self.guardian = runtime.Guardian(self.tmp)
        got_it, _ = self.guardian.claim()
        self.assertTrue(got_it)

    def tearDown(self):
        self.guardian.shutdown()
        self.guardian.release()

    def test_the_server_keeps_going_when_the_console_file_cannot_be_written(self):
        script = self.tmp / "loud.py"
        script.write_text(LOUD)
        watches = [{"name": "last", "on": "LAST-LINE-REACHED", "do": "note",
                    "why": "the reader got to the end"}]
        server = self.guardian.add_server([sys.executable, str(script)], str(self.tmp),
                                          flavor="fabric", watches=watches)
        server.console_path.parent.mkdir(parents=True, exist_ok=True)
        if server.console_path.exists() or server.console_path.is_symlink():
            server.console_path.unlink()
        # Every write to /dev/full fails with ENOSPC, like a full disk.
        server.console_path.symlink_to("/dev/full")
        server.start()
        self.assertTrue(wait_for(lambda: server.state == "running"),
                        "the ready line was never read")
        journal = self.guardian.journal
        self.assertTrue(wait_for(lambda: "matched 'last'" in journal.read_text()),
                        "the reader stopped before the end: the server would freeze")
        self.assertIn("still reading the console", journal.read_text())
        server.stop()


if __name__ == "__main__":
    unittest.main()
