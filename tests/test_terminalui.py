import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from terminalui import Output, Progress, Style, plain


class Terminal(io.StringIO):
    def isatty(self):
        return True


class OutputTests(unittest.TestCase):
    def setUp(self):
        environment = mock.patch.dict(os.environ, {'TERM': 'xterm'})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop('NO_COLOR', None)

    def test_plain_and_color_have_identical_content(self):
        def render(stream):
            output = Output(stream)
            output.banner('0.6.0')
            output.card('Server configured', 'w4ve run')
            output.table([{'name': 'Minecraft', 'ok': False, 'detail': 'stopped', 'repair': 'w4ve run'}])
            return stream.getvalue()
        with mock.patch.dict(os.environ, {'TERM': 'xterm'}):
            os.environ.pop('NO_COLOR', None)
            color = render(Terminal())
            self.assertIn('\033[', color)
            self.assertEqual(plain(color), render(io.StringIO()))
            for value in ('', '1'):
                with mock.patch.dict(os.environ, {'NO_COLOR': value}):
                    text = render(Terminal())
                    self.assertNotIn('\033', text)
                    self.assertEqual(text, plain(color))

    def test_json_and_dumb_terminal_never_color(self):
        with mock.patch.object(Style, 'machine', True):
            self.assertFalse(Output(Terminal()).color)
        with mock.patch.dict(os.environ, {'TERM': 'dumb'}):
            self.assertFalse(Output(Terminal()).color)

    def test_word_wrap_at_all_requested_widths(self):
        for width in (60, 80, 120):
            for stream in (Terminal(), io.StringIO()):
                output = Output(stream, width)
                source = 'A Minecraft server with a community and readable instructions. ' * 5
                output.write(source)
                self.assertTrue(all(len(plain(line)) <= width for line in stream.getvalue().splitlines()))
                self.assertEqual(stream.getvalue().split(), source.split())

    def test_ascii_terminal_symbols(self):
        stream = mock.Mock(encoding='cp1252')
        output = Output(stream)
        self.assertEqual([output.symbol(n) for n in ('ok', 'warn', 'bad', 'step', 'next')], ['ok', '!!', 'xx', '>', '->'])

    def test_progress_redraws_only_in_color_terminal(self):
        for stream in (Terminal(), io.StringIO()):
            output = Output(stream)
            progress = Progress('Downloading Minecraft 1.21.1', 1, 4, output)
            for percent in (0, 25, 50, 100):
                progress.update(percent)
            progress.finish()
            self.assertEqual('\r' in stream.getvalue(), bool(output.color))
            self.assertIn('[1/4]', stream.getvalue())
            self.assertIn('100%', stream.getvalue())

    def test_stderr_uses_its_own_terminal_capabilities(self):
        with contextlib.redirect_stdout(Terminal()):
            self.assertNotIn('\033', Output(io.StringIO()).mark('bad', 'error'))

    def test_normal_output_closes_a_live_progress_line(self):
        stream = Terminal()
        output = Output(stream)
        progress = Progress('Downloading Minecraft', 1, 4, output)
        progress.update(25)
        output.write('A useful diagnostic')
        self.assertIn('25%\nA useful diagnostic\n', plain(stream.getvalue()))
        self.assertNotIn(id(stream), Output.active)

    def test_plain_progress_does_not_repeat_the_completion_line(self):
        stream = io.StringIO()
        progress = Progress('Download', output=Output(stream))
        for percent in (0, 20, 50, 100, 100):
            progress.update(percent)
        self.assertEqual(len(stream.getvalue().splitlines()), 2)
        self.assertEqual(stream.getvalue().count('100%'), 1)

    def test_no_long_dash_or_ansi_in_plain_output(self):
        stream = io.StringIO()
        Output(stream).write('Hello — \033[31mworld\033[0m')
        self.assertEqual(stream.getvalue(), 'Hello , world\n')


if __name__ == '__main__':
    unittest.main()
