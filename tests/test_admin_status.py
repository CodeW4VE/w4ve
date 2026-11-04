import contextlib
import io
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve


class StatusBoardTests(unittest.TestCase):
    def test_stopped_and_ready_board_have_truthful_marks_and_repairs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nstart="java -jar server.jar"\n')
            server = w4ve.Server(root)
            rows = w4ve.status_board(server, processes=[], guardian=False)
            self.assertTrue(all(not row['ok'] and row['repair'] == 'w4ve run' for row in rows))
            processes = [{'name': 'server', 'state': 'running', 'ready': True}]
            self.assertTrue(all(row['ok'] and not row['repair'] for row in w4ve.status_board(server, processes=processes, guardian=True)))
            # Still loading is not broken: it waits, it is not red (4-nov).
            processes[0]['ready'] = None
            with contextlib.redirect_stdout(io.StringIO()) as out:
                w4ve.show_status_board(server, processes=processes, guardian=True)
            self.assertIn('\u2713 Guardian', out.getvalue())
            self.assertIn('\u2026 Minecraft', out.getvalue())
            self.assertIn('w4ve status --wait', out.getvalue())
            self.assertNotIn('\u2717', out.getvalue())
            # Stopped with the guardian up is broken, and `start` fixes it.
            processes[0].update(state='stopped', ready=False)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                w4ve.show_status_board(server, processes=processes, guardian=True)
            self.assertIn('\u2717 Minecraft', out.getvalue())
            self.assertIn('w4ve start', out.getvalue())


if __name__ == '__main__':
    unittest.main()
