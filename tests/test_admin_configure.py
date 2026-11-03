import contextlib
import argparse
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve
import piecesettings


class ConfigureExperienceTests(unittest.TestCase):
    def test_prompt_shows_and_accepts_declared_defaults(self):
        for kind, value in [('path', 'auto'), ('int', 7), ('path', 'python3')]:
            declaration = piecesettings.Declaration({'name': 'example', 'type': kind, 'default': value, 'help': 'Help'})
            with mock.patch.object(w4ve, '_prompt', side_effect=lambda question, default: str(default)) as prompt, contextlib.redirect_stdout(io.StringIO()):
                actual = w4ve._ask_one(declaration, None, {}, None, 'demo', None)
            self.assertEqual(actual, value)
            self.assertEqual(prompt.call_args.args[1], value)

    def test_setup_count_distinguishes_required_from_optional(self):
        server = mock.Mock()
        server.state = {'pieces': {'demo': {}}}
        with mock.patch.object(w4ve, 'missing_settings', return_value=[object()]), \
                mock.patch.object(sys.stdin, 'isatty', return_value=True), \
                mock.patch.object(w4ve, 'ask', return_value=False), contextlib.redirect_stdout(io.StringIO()) as out:
            w4ve.finish_install(server, 'demo', argparse.Namespace(dry_run=False))
        self.assertIn('1 required answer, plus optional settings', out.getvalue())

    def test_asset_plan_is_one_summary_with_full_plan_command(self):
        actions = [{'kind': 'asset', 'dest': 'w4ve/service/hub/module%s.py' % n} for n in range(40)]
        summary = w4ve.asset_plan_summary(actions)
        self.assertIn('40 service files in 1 folders', summary)
        self.assertIn('--dry-run', summary)
        self.assertNotIn('\n', summary)


if __name__ == '__main__':
    unittest.main()
