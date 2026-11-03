"""Behavior checks for presentation without a network or a running server."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve
from terminalui import plain


class Terminal(io.StringIO):
    def isatty(self):
        return True


class CliAppearanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'w4ve.toml').write_text('[server]\nmc="1.21.1"\ngame_dir="."\n', encoding='utf-8')
        self.index = self.root / 'index.json'
        self.index.write_text('{"schema":1,"pieces":{},"profiles":{}}', encoding='utf-8')

    def cli(self, *args):
        return w4ve.main(['--dir', str(self.root), '--index', str(self.index), *args])

    def test_install_card_prioritizes_missing_answers_over_restart(self):
        server = w4ve.Server(self.root)
        server.state['pieces']['demo'] = {'version': '1', 'pending_restart': True,
                'settings': [{'name': 'address', 'required': True, 'type': 'url', 'help': 'Chat address'}]}
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            w4ve.installation_card(server, mock.Mock(dry_run=False), 1)
        self.assertIn('1 pieces installed', stream.getvalue())
        self.assertIn('w4ve configure demo', stream.getvalue())

    def test_json_is_one_document_even_in_a_terminal_at_sixty_columns(self):
        for command in ('status', 'doctor'):
            with mock.patch.dict(os.environ, {'COLUMNS': '60', 'TERM': 'xterm'}), \
                    contextlib.redirect_stdout(Terminal()) as stream:
                self.cli(command, '--json')
            value = json.loads(stream.getvalue())
            self.assertEqual(value['schema'], f'w4ve.{command}/1')
            self.assertNotIn('\033', stream.getvalue())
            self.assertNotIn('Next step:', stream.getvalue())

    def test_error_uses_the_stderr_terminal(self):
        with mock.patch.dict(os.environ, {'TERM': 'xterm'}):
            os.environ.pop('NO_COLOR', None)
            with contextlib.redirect_stdout(Terminal()), contextlib.redirect_stderr(io.StringIO()) as stream:
                w4ve.problem('missing settings; `w4ve configure demo` fixes this')
        self.assertNotIn('\033', stream.getvalue())
        self.assertIn('w4ve configure demo', stream.getvalue())


if __name__ == '__main__':
    unittest.main()
