import sys
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runtime


class CrashRecoveryTests(unittest.TestCase):
    def test_foreground_crash_and_recovery_are_visible_to_the_operator(self):
        guardian = runtime.Guardian.__new__(runtime.Guardian)
        guardian.echo = True
        with tempfile.TemporaryDirectory() as directory:
            guardian.journal = Path(directory) / 'journal.log'
            with contextlib.redirect_stderr(io.StringIO()) as out:
                guardian.log('server: running -> crashed (exit 137, possible out-of-memory)')
                guardian.log('server: restarting (policy on-failure)')
            self.assertIn('exit 137', out.getvalue())
            self.assertIn('restarting', out.getvalue())
            self.assertIn('crashed', guardian.journal.read_text())

    def test_launcher_progress_is_compact_and_failures_stay_visible(self):
        output = runtime.ConsoleOutput()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            for number in range(100):
                output.write('server', 'Unpacking library-%s.jar' % number)
            output.write('server', 'ERROR: failed to download a library')
        self.assertEqual(len(out.getvalue().splitlines()), 3)
        self.assertIn('100 files', out.getvalue())
        self.assertIn('ERROR: failed', out.getvalue())

    def test_killed_child_reports_cause_and_restarts(self):
        for code in (-9, 137):
            guardian = mock.Mock()
            guardian.run_dir = Path(tempfile.mkdtemp())
            process = runtime.Watched('server', ['java'], '.', guardian, restart='on-failure')
            process.proc = mock.Mock()
            process.proc.wait.return_value = code
            with mock.patch.object(process, 'start', return_value=(True, 'started')) as start, \
                    mock.patch.object(runtime.time, 'sleep'):
                process._reap()
            self.assertEqual(process.exit_code, code)
            self.assertFalse(process.ready)
            self.assertTrue(any('possible out-of-memory' in str(c) for c in guardian.log.call_args_list))
            start.assert_called_once()

    def test_crash_loop_and_explicit_stop_do_not_restart(self):
        guardian = mock.Mock()
        process = runtime.Watched('server', ['java'], '.', guardian, restart='on-failure')
        process.proc = mock.Mock()
        process.proc.wait.return_value = 137
        process.deaths = [runtime.time.time()] * 2
        with mock.patch.object(process, 'start') as start:
            process._reap()
        start.assert_not_called()
        self.assertTrue(process.give_up)
        process.asked_to_stop = True
        with mock.patch.object(process, 'start') as start:
            process._reap()
        start.assert_not_called()
        self.assertEqual(process.state, 'stopped')


if __name__ == '__main__':
    unittest.main()
