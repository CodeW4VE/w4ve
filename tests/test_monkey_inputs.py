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


class AddressWarningsCase(unittest.TestCase):
    """The public address is checked while it is typed, never refused."""

    def warnings(self, url, found):
        from unittest import mock
        with mock.patch.object(w4ve, '_lookup', return_value=[w4ve.ipaddress.ip_address(a) for a in found]):
            return w4ve.address_warnings(url)

    def test_a_name_without_dns_says_to_create_the_record(self):
        (warning,) = self.warnings('https://chat.example.com', [])
        self.assertIn('no DNS record yet', warning)
        self.assertIn('A record for chat.example.com', warning)

    def test_a_private_address_is_unreachable_from_outside(self):
        (warning,) = self.warnings('https://chat.example.com', ['192.168.1.20'])
        self.assertIn('private address', warning)

    def test_a_public_https_address_is_quiet(self):
        self.assertEqual(self.warnings('https://chat.example.com', ['8.8.8.8']), [])

    def test_http_is_unencrypted(self):
        (warning,) = self.warnings('http://chat.example.com', ['8.8.8.8'])
        self.assertIn('https://chat.example.com', warning)

    def test_local_test_hosts_are_not_checked(self):
        self.assertEqual(w4ve.address_warnings('http://localhost:8080'), [])
        self.assertEqual(w4ve.address_warnings('http://chat.test'), [])

    def test_a_slow_lookup_does_not_hang_the_question(self):
        import time
        from unittest import mock
        with mock.patch.object(w4ve, '_lookup', side_effect=lambda host: time.sleep(2) or []):
            (warning,) = w4ve.address_warnings('https://chat.example.com', timeout=0.2)
        self.assertIn('took more than', warning)


class UnexpectedErrorCase(unittest.TestCase):
    """A bug in w4ve shows one line and leaves the traceback in a file."""

    def test_the_traceback_goes_to_a_log_file(self):
        import contextlib
        import io
        import os
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as cache:
            screen = io.StringIO()
            with mock.patch.dict(os.environ, {'XDG_CACHE_HOME': cache, 'W4VE_DEBUG': ''}), \
                    mock.patch.object(w4ve, 'cmd_list', side_effect=RuntimeError('boom')), \
                    mock.patch.object(w4ve, 'load_index', return_value={'schema': 1, 'pieces': {}, 'profiles': {}}), \
                    mock.patch.object(w4ve.Server, 'find', return_value=None), \
                    contextlib.redirect_stderr(screen), contextlib.redirect_stdout(screen):
                self.assertEqual(w4ve.main(['list']), 1)
            (log,) = (Path(cache) / 'w4ve' / 'logs').glob('error-*.log')
            self.assertIn('RuntimeError: boom', log.read_text(encoding='utf-8'))
            self.assertIn('Traceback (most recent call last)', log.read_text(encoding='utf-8'))
            self.assertNotIn('Traceback', screen.getvalue())
            self.assertIn('unexpected error: RuntimeError: boom', screen.getvalue())
            self.assertIn('w4ve doctor', screen.getvalue())


if __name__ == '__main__':
    unittest.main()
