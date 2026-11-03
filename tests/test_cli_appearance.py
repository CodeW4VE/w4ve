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

    def test_yes_no_reprompts_with_reason_and_default(self):
        prompts = []
        answers = iter(['perhaps', '2'])
        def answer(prompt):
            prompts.append(prompt)
            return next(answers)
        with mock.patch.object(sys.stdin, 'isatty', return_value=True), \
                mock.patch('builtins.input', side_effect=answer), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertFalse(w4ve.ask('Share chat?', default=True))
        self.assertTrue(all('[yes]' in prompt for prompt in prompts))
        self.assertIn('not understood', errors.getvalue())

    def test_accented_spanish_yes_remains_supported(self):
        with mock.patch.object(sys.stdin, 'isatty', return_value=True), \
                mock.patch('builtins.input', return_value='sí'), contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(w4ve.ask('Share chat?', default=False))

    def test_multi_selection_rejects_zero_and_partial_answers(self):
        with mock.patch.object(w4ve, '_prompt', side_effect=['0,1', '1,99', '1,2']), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            chosen = w4ve._pick_many([('a', 'A'), ('b', 'B')], 'Channels', [])
        self.assertEqual(chosen, ['a', 'b'])
        self.assertEqual(errors.getvalue().count('no selection was changed'), 2)

    def test_question_uses_short_help_but_show_preserves_details(self):
        declaration = w4ve.settings_module().Declaration({'name': 'days', 'type': 'int', 'default': 7,
                'title': 'Keep images', 'prompt_help': 'Delete images after this many days.',
                'help': 'Detailed explanation of image retention and backups.'})
        with mock.patch.object(w4ve, '_prompt', return_value='7'), contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(w4ve._ask_one(declaration, None, {}, None, 'demo', None), 7)
        self.assertIn(declaration.data['prompt_help'], stream.getvalue())
        self.assertNotIn('Detailed explanation', stream.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            w4ve._show_settings(None, 'demo', [declaration], {})
        self.assertIn(declaration.help, stream.getvalue())

    def test_status_table_content_and_alignment_at_all_widths(self):
        from terminalui import Output
        rows = [{'name': 'Guardian', 'ok': True, 'detail': 'running', 'repair': ''},
                {'name': 'Minecraft', 'ok': False, 'detail': 'stopped', 'repair': 'w4ve run'}]
        for width in (60, 80, 120):
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                Output(width=width).table(rows)
            lines = stream.getvalue().splitlines()
            self.assertEqual(lines[0].index('running'), lines[1].index('stopped'))
            self.assertTrue(all(len(line) <= width for line in lines))
            self.assertIn('w4ve run', lines[-1])

    def test_parser_errors_with_json_never_emit_escapes(self):
        with mock.patch.dict(os.environ, {'TERM': 'xterm'}):
            os.environ.pop('NO_COLOR', None)
            with contextlib.redirect_stdout(Terminal()), contextlib.redirect_stderr(Terminal()) as stream:
                with self.assertRaises(SystemExit) as caught:
                    self.cli('status', '--json', '--unknown')
            self.assertEqual(caught.exception.code, 2)
            self.assertNotIn('\033', stream.getvalue())

    def test_script_name_listing_stays_one_name_per_line(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(self.cli('help', '--names'), 0)
        self.assertIn('init', stream.getvalue().splitlines())
        self.assertNotIn('Next step:', stream.getvalue())

    def test_http_configuration_is_never_wrapped_or_given_a_card(self):
        body = '    alias "' + '/long directory' * 10 + '";\n'
        with mock.patch.object(w4ve, 'http_routes', return_value=[{}]), \
                mock.patch.object(w4ve, 'render_nginx', return_value=body), \
                mock.patch.dict(os.environ, {'COLUMNS': '60'}), \
                contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(self.cli('http', 'nginx'), 0)
        self.assertEqual(stream.getvalue(), body + '\n')

    def test_child_argv_cannot_overwrite_the_cli_command_identity(self):
        args = w4ve.build_parser().parse_args(['exec-service', 'chat', '--', 'status'])
        self.assertIsInstance(args.command, list)
        self.assertEqual(args.cli_command, 'exec-service')
        self.assertTrue(w4ve.machine_output(args))

    def test_main_content_matches_in_terminal_pipe_and_no_color(self):
        commands = [('status',), ('doctor',), ('init', '--force', '--dry-run', '--mc', '1.21.1', '-y')]
        for width in (60, 80, 120):
            for command in commands:
                outputs = []
                for mode in ('color', 'pipe', 'no-color'):
                    stream = io.StringIO() if mode == 'pipe' else Terminal()
                    with mock.patch.dict(os.environ, {'COLUMNS': str(width), 'TERM': 'xterm'}), \
                            mock.patch.object(w4ve, 'runtime_module', return_value=None), \
                            mock.patch.object(w4ve, 'java_on_path', return_value=21), \
                            contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                        os.environ.pop('NO_COLOR', None)
                        if mode == 'no-color':
                            os.environ['NO_COLOR'] = ''
                        self.cli(*command)
                    content = stream.getvalue()
                    if mode == 'color':
                        self.assertIn('\033', content)
                    else:
                        self.assertNotIn('\033', content)
                    outputs.append(plain(content))
                self.assertEqual(outputs[0], outputs[1])
                self.assertEqual(outputs[0], outputs[2])


if __name__ == '__main__':
    unittest.main()
