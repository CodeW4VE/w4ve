import contextlib
import argparse
import io
import os
import tempfile
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve
import piecesettings


BAD = 'MTA' + 'b' * 21 + '.GhIjKl.' + 'b' * 30
GOOD = 'MTA' + 'g' * 21 + '.GhIjKl.' + 'g' * 30


class ConfigureExperienceTests(unittest.TestCase):
    def test_missing_music_dependencies_offer_to_leave_it_off(self):
        declaration = piecesettings.Declaration({'name': 'music', 'type': 'bool', 'default': False, 'help': 'Music'})
        with mock.patch.object(w4ve, 'ask', side_effect=[True, True]), \
                mock.patch.object(w4ve.shutil, 'which', return_value=None), \
                mock.patch.object(w4ve.subprocess, 'run', return_value=mock.Mock(returncode=1)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(w4ve._ask_one(declaration, None, {}, None, 'wavechat-server', None))

    def test_translation_checks_the_selected_interpreter(self):
        with mock.patch.object(w4ve.subprocess, 'run', return_value=mock.Mock(returncode=1)) as run:
            self.assertEqual(w4ve.feature_requirements('translation', {'python_bin': '/chosen/python'}), ['Argos Translate'])
        self.assertEqual(run.call_args.args[0][0], '/chosen/python')

    def test_optional_secret_can_be_cleared_but_required_cannot(self):
        optional = piecesettings.Declaration({'name': 'upload_secret', 'type': 'secret', 'required': False, 'help': 'Optional'})
        self.assertEqual(optional.coerce(''), '')
        required = piecesettings.Declaration({'name': 'token', 'type': 'secret', 'required': True, 'help': 'Required'})
        with self.assertRaises(piecesettings.SettingError):
            required.coerce('')

    def test_returning_configuration_starts_with_the_missing_required_answer(self):
        declarations = piecesettings.declarations_of({'settings': [
            {'name': 'already_answered', 'type': 'text', 'required': True, 'help': 'Existing'},
            {'name': 'upload_secret', 'type': 'secret', 'required': False, 'help': 'Optional'},
            {'name': 'public_url', 'type': 'url', 'required': True, 'help': 'Address'}]})
        server = mock.Mock(root=Path('.'))
        server.state = {'pieces': {'demo': {}}}
        server.settings_of.return_value = {'already_answered': 'yes', 'music': False}
        with mock.patch.object(w4ve, 'need_server', return_value=server), \
                mock.patch.object(w4ve, 'declarations_for', return_value=declarations), \
                mock.patch.object(w4ve, '_ask_one', return_value='https://example.test') as ask, \
                mock.patch.object(w4ve, 'missing_settings', return_value=[]), \
                mock.patch.object(w4ve, 'prepare_configured_piece', return_value=0), \
                contextlib.redirect_stdout(io.StringIO()):
            args = argparse.Namespace(id='demo', show=False, dry_run=False, set=None, all=False)
            self.assertEqual(w4ve.cmd_configure(args, None), 0)
        self.assertEqual([c.args[0].name for c in ask.call_args_list], ['public_url'])

    def first_configure(self, block_answer):
        declarations = piecesettings.declarations_of({'settings': [
            {'name': 'native_chat', 'type': 'bool', 'default': True, 'title': 'Native chat', 'help': 'Chat'},
            {'name': 'public_url', 'type': 'url', 'required': True, 'title': 'Public address', 'help': 'Address'},
            {'name': 'uploads', 'type': 'bool', 'default': True, 'title': 'Uploads', 'help': 'Uploads'}]})
        server = mock.Mock(root=Path('.'))
        server.state = {'pieces': {'demo': {}}}
        server.settings_of.return_value = {}
        with mock.patch.object(w4ve, 'need_server', return_value=server), \
                mock.patch.object(w4ve, 'declarations_for', return_value=declarations), \
                mock.patch.object(w4ve, '_ask_one', side_effect=['https://example.test', False, False]) as ask_one, \
                mock.patch.object(w4ve, 'ask', return_value=block_answer) as block, \
                mock.patch.object(w4ve, 'missing_settings', return_value=[]), \
                mock.patch.object(w4ve, 'prepare_configured_piece', return_value=0), \
                mock.patch.object(w4ve, '_configure_pairing', return_value=0), \
                mock.patch.object(w4ve, 'setup_next_step'), \
                mock.patch.object(sys.stdin, 'isatty', return_value=True), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            args = argparse.Namespace(id='demo', show=False, dry_run=False, set=None, all=False)
            self.assertEqual(w4ve.cmd_configure(args, None), 0)
        return [c.args[0].name for c in ask_one.call_args_list], ask_one, block, out.getvalue()

    def test_first_run_asks_the_required_ones_and_offers_the_rest_as_a_block(self):
        asked, ask_one, block, out = self.first_configure(False)
        self.assertEqual(asked, ['public_url'])
        self.assertEqual(ask_one.call_args.kwargs['position'], '[1/1] ')
        self.assertIn('Go through the optional ones now?', block.call_args.args[0])
        self.assertIn('2 optional settings', out)
        self.assertIn('Native chat, Uploads', out)
        self.assertIn('w4ve configure demo --all', out)

    def test_saying_yes_to_the_block_asks_each_optional_one(self):
        asked, ask_one, _, _ = self.first_configure(True)
        self.assertEqual(asked, ['public_url', 'native_chat', 'uploads'])
        self.assertEqual(ask_one.call_args.kwargs['position'], '[3/3] ')

    def test_secret_file_and_variable_are_resolved_without_printing_them(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'token'
            path.write_text('fixture-secret\n')
            self.assertEqual(w4ve.secret_input('@' + str(path)), 'fixture-secret')
        with mock.patch.dict(os.environ, {'W4VE_TEST_SECRET': 'fixture-secret'}):
            self.assertEqual(w4ve.secret_input('$W4VE_TEST_SECRET'), 'fixture-secret')

    def test_invalid_token_reprompts_before_discovery_questions(self):
        provider = w4ve.discover_module()
        declaration = piecesettings.Declaration({'name': 'discord_token', 'type': 'secret', 'required': False, 'help': 'Bot token'})
        with mock.patch.object(w4ve, '_prompt', side_effect=[BAD, GOOD]), \
                mock.patch.object(provider, 'discord_me', side_effect=[provider.DiscoveryError('invalid bot token'), {'id': '1'}]) as validate, \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(w4ve._ask_one(declaration, None, {}, None, 'demo', None), GOOD)
        self.assertEqual(validate.call_count, 2)
        self.assertNotIn(BAD, out.getvalue() + err.getvalue())

    def test_a_badly_shaped_token_is_refused_without_asking_discord(self):
        provider = w4ve.discover_module()
        declaration = piecesettings.Declaration({'name': 'discord_token', 'type': 'secret', 'required': False, 'help': 'Bot token'})
        with mock.patch.object(w4ve, '_prompt', side_effect=['abc', GOOD]), \
                mock.patch.object(provider, 'discord_me', return_value={'id': '1'}) as validate, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(w4ve._ask_one(declaration, None, {}, None, 'demo', None), GOOD)
        self.assertEqual(validate.call_count, 1)
        self.assertIn('does not look like a Discord token', err.getvalue())

    def test_cat_of_a_file_offers_to_read_that_file(self):
        provider = w4ve.discover_module()
        declaration = piecesettings.Declaration({'name': 'discord_token', 'type': 'secret', 'required': False, 'help': 'Bot token'})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'token.txt'
            path.write_text(GOOD + '\n')
            with mock.patch.object(w4ve, '_prompt', side_effect=['cat ' + str(path)]), \
                    mock.patch.object(w4ve, 'ask', return_value=True), \
                    mock.patch.object(provider, 'discord_me', return_value={'id': '1'}), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(w4ve._ask_one(declaration, None, {}, None, 'demo', None), GOOD)
        self.assertIn('looks like a command or a path', out.getvalue())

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
