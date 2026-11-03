import argparse
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve


class AutomaticSetupTests(unittest.TestCase):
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
        server.settings_of.return_value = {'capture_game_chat': True}
        with mock.patch.object(w4ve, 'cmd_source', return_value=0) as source, contextlib.redirect_stdout(io.StringIO()) as out:
            code = w4ve.prepare_configured_piece(server, 'wavechat-server', argparse.Namespace(dry_run=False))
        self.assertEqual(code, 0)
        source.assert_called_once()
        self.assertTrue(source.call_args.args[0].chat)
        self.assertTrue(source.call_args.args[0].yes)
        self.assertIn('w4ve source prepare --chat', out.getvalue())

    def test_no_capture_or_dry_run_never_prepares_source(self):
        server = mock.Mock(root=Path('.'))
        server.config = {}
        with mock.patch.object(w4ve, 'cmd_source') as source:
            for settings, dry in [({}, False), ({'capture_game_chat': False}, False), ({'capture_game_chat': True}, True)]:
                server.settings_of.return_value = settings
                w4ve.prepare_configured_piece(server, 'wavechat-server', argparse.Namespace(dry_run=dry))
        source.assert_not_called()

    def test_service_is_prepared_after_configuration_with_one_confirmation(self):
        server = mock.Mock(root=Path('.'))
        server.config = {'services': {'hub': {'python_requires': ['fastapi'], 'command': ['python3', '-m', 'hub']}}}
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
        self.assertIn('w4ve prepare hub --yes', out.getvalue())


if __name__ == '__main__':
    unittest.main()
