import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install


class InstallerExperienceTests(unittest.TestCase):
    def test_new_install_does_not_claim_existing_servers(self):
        with mock.patch.object(sys, 'argv', ['install.py', '--archive', 'fixture.tar.gz', '--setup', 'none']), \
                mock.patch.object(install, 'install', return_value=Path('/fixture/bin/w4ve')), \
                mock.patch.object(install, 'setup_path'), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(install.main(), 0)
        self.assertNotIn('Existing server', out.getvalue())

    def test_an_update_points_at_status_not_at_init(self):
        # 20-dic: `w4ve self-update` runs install.py --setup none --no-path, and
        # every update said "Next step: w4ve init" beside a server that existed.
        with tempfile.TemporaryDirectory() as directory:
            bin_dir = Path(directory)
            (bin_dir / 'w4ve').write_text('old')
            argv = ['install.py', '--archive', 'fixture.tar.gz', '--setup', 'none', '--no-path', '--bin-dir', str(bin_dir)]
            with mock.patch.object(sys, 'argv', argv), \
                    mock.patch.object(install, 'install', return_value=bin_dir / 'w4ve'), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(install.main(), 0)
        said = out.getvalue()
        self.assertIn('W4VE updated', said)
        self.assertIn('w4ve run --take-over', said)
        self.assertNotIn('w4ve restart', said)
        self.assertNotIn('w4ve init', said)

    def test_a_first_install_still_points_at_init(self):
        with tempfile.TemporaryDirectory() as directory:
            bin_dir = Path(directory)
            argv = ['install.py', '--archive', 'fixture.tar.gz', '--setup', 'none', '--no-path', '--bin-dir', str(bin_dir)]
            with mock.patch.object(sys, 'argv', argv), \
                    mock.patch.object(install, 'install', return_value=bin_dir / 'w4ve'), \
                    mock.patch.object(install, 'read_archive', return_value=('1.1.0',)), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(install.main(), 0)
        self.assertIn('w4ve init', out.getvalue())
        self.assertNotIn('W4VE updated', out.getvalue())

    def test_numbered_menu_runs_the_command_it_shows(self):
        stream = io.StringIO('1\nmy server\n')
        stream.isatty = lambda: True
        with mock.patch.object(sys, 'stdin', stream), mock.patch.object(install.subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()) as out:
            run.return_value.returncode = 0
            self.assertEqual(install.first_steps(Path('/fixture/bin/w4ve')), 0)
        self.assertIn('2) Use a server I already have', out.getvalue())
        self.assertEqual(run.call_args.args[0], [str(Path('/fixture/bin/w4ve')), '--dir', 'my server', 'init', '--create'])
        self.assertIn('--create', out.getvalue())

    def test_enter_creates_a_new_server_in_home(self):
        stream = io.StringIO('\n\n')
        stream.isatty = lambda: True
        with mock.patch.object(sys, 'stdin', stream), mock.patch.object(install.subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()):
            run.return_value.returncode = 0
            self.assertEqual(install.first_steps(Path('/fixture/bin/w4ve')), 0)
        self.assertEqual(run.call_args.args[0][-2:], ['init', '--create'])
        self.assertEqual(run.call_args.args[0][2], str(Path('~/server').expanduser()))

    def test_reuses_user_writable_bin_already_on_path(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / 'bin').mkdir()
            with mock.patch.object(Path, 'home', return_value=home), mock.patch.dict(os.environ, {'PATH': str(home / 'bin')}):
                self.assertEqual(install.default_bin_dir(), home / 'bin')

    def test_path_profile_is_idempotent_and_shell_quoted(self):
        with tempfile.TemporaryDirectory(prefix='w4ve space ') as directory:
            home = Path(directory)
            with mock.patch.object(Path, 'home', return_value=home), mock.patch.dict(os.environ, {'PATH': '', 'SHELL': '/bin/bash'}), contextlib.redirect_stdout(io.StringIO()):
                install.setup_path(home / 'bin/w4ve')
                install.setup_path(home / 'bin/w4ve')
            for name in ('.profile', '.bashrc'):
                text = (home / name).read_text()
                self.assertEqual(text.count('export PATH='), 1)
                self.assertIn("'", text)


if __name__ == '__main__':
    unittest.main()
