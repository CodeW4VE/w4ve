import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve


class InitExperienceTests(unittest.TestCase):
    def test_ready_message_has_connection_stop_and_next_command(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\ngame_dir="."\n')
            (root / 'server.properties').write_text('server-ip=192.0.2.5\nserver-port=25566\n')
            with contextlib.redirect_stdout(io.StringIO()) as out:
                w4ve.show_connection(w4ve.Server(root))
            self.assertIn('192.0.2.5:25566', out.getvalue())
            self.assertIn('Ctrl+C', out.getvalue())
            self.assertIn('w4ve status', out.getvalue())

    def test_eula_empty_reprompts_but_no_and_eof_cancel(self):
        with mock.patch('builtins.input', side_effect=['', 'maybe', 'yes']) as prompt, contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(w4ve.ask_eula())
        self.assertEqual(prompt.call_count, 3)
        for answer in ('no', EOFError()):
            with mock.patch('builtins.input', side_effect=[answer]):
                self.assertFalse(w4ve.ask_eula())

    def test_invalid_version_fails_before_any_download_or_write(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(w4ve, 'fabric_launcher_url') as fabric, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(w4ve.main(['--dir', directory, 'init', '--create', '--mc', 'y', '--accept-eula', '-y']), 2)
            fabric.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_missing_folder_is_created_only_on_apply(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'new' / 'server'
            for dry in (True, False):
                argv = ['--dir', str(target), 'init', '--mc', '1.21.1', '-y']
                if dry:
                    argv.append('--dry-run')
                with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(w4ve, 'java_on_path', return_value=21):
                    self.assertEqual(w4ve.main(argv), 0)
                self.assertEqual(target.exists(), not dry)
            self.assertTrue((target / 'w4ve.toml').is_file())


if __name__ == '__main__':
    unittest.main()
