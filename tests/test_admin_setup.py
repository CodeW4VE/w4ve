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
    def test_capture_opt_in_runs_real_source_command_once(self):
        server = mock.Mock(root=Path('.'))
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
        with mock.patch.object(w4ve, 'cmd_source') as source:
            for settings, dry in [({}, False), ({'capture_game_chat': False}, False), ({'capture_game_chat': True}, True)]:
                server.settings_of.return_value = settings
                w4ve.prepare_configured_piece(server, 'wavechat-server', argparse.Namespace(dry_run=dry))
        source.assert_not_called()


if __name__ == '__main__':
    unittest.main()
