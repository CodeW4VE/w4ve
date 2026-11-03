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
