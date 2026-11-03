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


if __name__ == '__main__':
    unittest.main()
