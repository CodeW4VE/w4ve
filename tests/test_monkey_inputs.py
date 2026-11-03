"""What an admin actually types by mistake (prueba del 2-nov), and what w4ve does with it."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import w4ve  # noqa: E402


class LooksLikeFileCase(unittest.TestCase):
    def test_a_cat_command_points_at_its_file(self):
        self.assertEqual(w4ve.looks_like_file('cat /opt/bot/token.txt'), Path('/opt/bot/token.txt'))
        self.assertEqual(w4ve.looks_like_file('sudo cat "/opt/bot/token.txt"'), Path('/opt/bot/token.txt'))

    def test_a_bare_path_is_a_path(self):
        self.assertEqual(w4ve.looks_like_file('/opt/bot/token.txt'), Path('/opt/bot/token.txt'))
        self.assertEqual(w4ve.looks_like_file('~/token.txt'), Path('~/token.txt').expanduser())

    def test_a_real_token_is_not_a_path(self):
        token = 'MTA' + 'x' * 21 + '.GhIjKl.' + 'y' * 30
        self.assertIsNone(w4ve.looks_like_file(token))
        self.assertIsNone(w4ve.looks_like_file('hunter2'))


class DiscordTokenFormatCase(unittest.TestCase):
    def test_shape(self):
        self.assertTrue(w4ve.DISCORD_TOKEN.fullmatch('MTA' + 'x' * 21 + '.GhIjKl.' + 'y' * 30))
        for wrong in ('abc', 'cat /opt/token.txt', 'y', 'a.b.c', 'no-es-un-token'):
            self.assertIsNone(w4ve.DISCORD_TOKEN.fullmatch(wrong), wrong)


class RunnableHereCase(unittest.TestCase):
    """The next step printed after init has to work when pasted as it is."""

    def test_from_another_folder_it_says_cd_first(self):
        import os
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as home:
            server = (Path(home) / 'server').resolve()
            server.mkdir()
            here = os.getcwd()
            os.chdir(home)
            try:
                with mock.patch.object(w4ve.shutil, 'which', return_value='/usr/bin/w4ve'):
                    self.assertEqual(w4ve.runnable_here(server, 'w4ve run'),
                                     f"cd {w4ve.shlex.quote(str(server))} && w4ve run")
                os.chdir(server)
                with mock.patch.object(w4ve.shutil, 'which', return_value='/usr/bin/w4ve'):
                    self.assertEqual(w4ve.runnable_here(server, 'w4ve run'), 'w4ve run')
            finally:
                os.chdir(here)

    def test_a_shell_without_w4ve_on_path_gets_the_full_path(self):
        import os
        from unittest import mock
        root = Path.cwd().resolve()
        with mock.patch.dict(os.environ, {'W4VE_COMMAND': '/home/a/.local/bin/w4ve'}), \
                mock.patch.object(w4ve.shutil, 'which', return_value=None):
            self.assertEqual(w4ve.runnable_here(root, 'w4ve run'), '/home/a/.local/bin/w4ve run')


if __name__ == '__main__':
    unittest.main()
