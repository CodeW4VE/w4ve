import argparse
import contextlib
import io
import json
import tempfile
import zipfile
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve


class AutomaticSetupTests(unittest.TestCase):
    def test_other_cli_paths_report_setup_failure_without_a_traceback(self):
        with mock.patch.object(w4ve, 'cmd_update', side_effect=w4ve.SetupFailure('hub setup failed')), \
                mock.patch.object(w4ve, 'load_index', return_value={'schema': 1}), \
                contextlib.redirect_stderr(io.StringIO()) as out:
            self.assertEqual(w4ve.main(['update']), 1)
        self.assertIn('hub setup failed', out.getvalue())

    def test_failed_preparation_is_not_reported_as_a_ready_installation(self):
        server = mock.Mock(root=Path('.'))
        server.state = {'pieces': {'demo': {}}}
        with mock.patch.object(w4ve, 'missing_settings', return_value=[]), \
                mock.patch.object(w4ve, 'prepare_configured_piece', return_value=1), \
                mock.patch.object(w4ve, 'setup_next_step') as next_step:
            self.assertEqual(w4ve.finish_install(server, 'demo', argparse.Namespace(dry_run=False)), 1)
        next_step.assert_not_called()

    def test_required_link_cannot_finish_without_native_chat_and_discord(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\n[settings.wavechat-server]\nrequire_link=true\nnative_chat=false\n')
            server = w4ve.Server(root)
            server.state['pieces']['wavechat-server'] = {'settings': [
                {'name': 'native_chat', 'type': 'bool', 'default': True},
                {'name': 'discord_token', 'type': 'secret', 'required': False}]}
            self.assertEqual([d.name for d in w4ve.missing_settings(server, 'wavechat-server')], ['native_chat', 'discord_token'])

    def test_required_link_setting_reaches_the_companion_and_preserves_other_options(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nkind="server"\n[settings.wavechat-server]\nrequire_link=true\nlink_discord_url="https://discord.gg/fixture"\n')
            path = root / w4ve.COMPANION_CONFIG
            path.parent.mkdir(parents=True)
            path.write_text('{\n// keep my comment\n"check_replies":true\n}')
            server = w4ve.Server(root)
            server.state['pieces']['wavechat-server'] = {'version': '1.1.0'}
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(w4ve.prepare_configured_piece(server, 'wavechat-server', argparse.Namespace()), 0)
            text = path.read_text()
            self.assertIn('// keep my comment', text)
            values = w4ve._read_lenient_json(path)
            self.assertTrue(values['require_link'])
            self.assertTrue(values['check_replies'])
            self.assertEqual(values['link_discord_url'], 'https://discord.gg/fixture')
            self.assertTrue(w4ve.Server(root).state['pieces']['wavechat-server']['pending_restart'])

    def test_setup_prepares_companion_and_proxy_snippet_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nkind="server"\nmc="1.21.1"\n[http.chat]\npath="/v2/"\nproxy="127.0.0.1:8792"\n')
            client = root / 'w4ve/client/wavechat-5.0.0+1.21.jar'
            client.parent.mkdir(parents=True)
            with zipfile.ZipFile(client, 'w') as jar:
                jar.writestr('fabric.mod.json', json.dumps({'id': 'wavechat', 'version': '5.0.0', 'environment': '*', 'depends': {'minecraft': '>=1.21 <1.21.2'}}))
                jar.writestr('xyz/w4ve/wavemotes/server/IdentityBinding.class', b'fixture')
            server = w4ve.Server(root)
            entry = {'version': '1.1.0', 'source': 'package', 'files': {}, 'capture_owner': 'bridge'}
            server.state['pieces']['wavechat-server'] = entry
            with contextlib.redirect_stdout(io.StringIO()) as out:
                w4ve.setup_next_step(server, 'wavechat-server', {'version': '1.1.0', 'files': {}})
                w4ve.setup_next_step(server, 'wavechat-server', entry)
            self.assertEqual(len(list((root / 'mods').glob('*.jar'))), 1)
            self.assertEqual((root / 'mods' / client.name).read_bytes(), client.read_bytes())
            self.assertTrue((root / 'w4ve/generated/wavechat-nginx.conf').is_file())
            self.assertIn('Next step:', out.getvalue())
            self.assertIn('w4ve run', out.getvalue())
            self.assertEqual(w4ve.Server(root).state['pieces']['wavechat-server']['capture_owner'], 'bridge')

    def test_pending_restart_names_the_command_without_a_guardian(self):
        server = mock.Mock(pending=['wavechat-server'])
        server.config = {}
        with mock.patch.object(w4ve, 'runtime_module', return_value=None), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(w4ve.report_pending(server, 1, argparse.Namespace(dry_run=False)), 0)
        self.assertIn('Restart with `w4ve run`', out.getvalue())

    def test_source_error_keeps_the_concrete_reason(self):
        with mock.patch.object(w4ve, 'need_server', return_value=mock.Mock()), \
                mock.patch('sourceprep.plan', side_effect=ValueError('Fabric loader 0.15 is too old')), \
                contextlib.redirect_stderr(io.StringIO()) as out:
            args = argparse.Namespace(action='prepare', bridge_file=None, fabric_api=None, chat=True, retention=None, java=None)
            self.assertEqual(w4ve.cmd_source(args, None), 1)
        self.assertIn('Fabric loader 0.15 is too old', out.getvalue())

    def test_capture_opt_in_runs_real_source_command_once(self):
        server = mock.Mock(root=Path('.'))
        server.config = {}
        server.game_dir = '.'
        server.state = {'pieces': {}}
        server.settings_of.return_value = {'capture_game_chat': True}
        with mock.patch.object(w4ve, '_companion_settings') as companion, mock.patch.object(w4ve, 'cmd_source', return_value=0) as source, contextlib.redirect_stdout(io.StringIO()) as out:
            code = w4ve.prepare_configured_piece(server, 'wavechat-server', argparse.Namespace(dry_run=False))
        self.assertEqual(code, 0)
        source.assert_called_once()
        self.assertTrue(source.call_args.args[0].chat)
        self.assertTrue(source.call_args.args[0].yes)
        self.assertIn('w4ve source prepare --chat', out.getvalue())
        self.assertEqual(companion.call_args.kwargs['options'], {'native_capture_channel': ''})
        self.assertEqual(server.state['pieces']['wavechat-server']['capture_owner'], 'bridge')

    def test_no_capture_or_dry_run_never_prepares_source(self):
        server = mock.Mock(root=Path('.'))
        server.config = {}
        server.state = {'pieces': {}}
        with mock.patch.object(w4ve, 'cmd_source') as source:
            for settings, dry in [({}, False), ({'capture_game_chat': False}, False), ({'capture_game_chat': True}, True)]:
                server.settings_of.return_value = settings
                w4ve.prepare_configured_piece(server, 'wavechat-server', argparse.Namespace(dry_run=dry))
        source.assert_not_called()

    def test_service_is_prepared_after_configuration_with_one_confirmation(self):
        server = mock.Mock(root=Path('.'))
        server.config = {'services': {'hub': {'python_requires': ['fastapi'], 'command': ['python3', '-m', 'hub']}}}
        server.state = {'pieces': {}}
        server.settings_of.return_value = {}
        with mock.patch.object(w4ve, 'owner_of', return_value='wavechat-server'), \
                mock.patch('serviceprep.plan', return_value={'requirements': ['fastapi'], 'extras': []}), \
                mock.patch.object(w4ve, 'with_answers', return_value=({'command': ['python3', '-m', 'hub']}, {})), \
                mock.patch.object(w4ve, 'cmd_prepare', return_value=0) as prepare, \
                mock.patch.object(w4ve, 'Server', return_value=server), \
                mock.patch.object(w4ve, 'ask', return_value=True) as ask, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(w4ve.prepare_configured_piece(server, 'wavechat-server', argparse.Namespace(yes=False)), 0)
        ask.assert_called_once()
        prepare.assert_called_once()
        self.assertEqual(prepare.call_args.args[0].service, 'hub')
        self.assertIn('hub needs its own Python environment', out.getvalue())


if __name__ == '__main__':
    unittest.main()
