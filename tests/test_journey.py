"""The admin's way forward, as found broken by the 4-nov new-admin test.

Every test here is one place where following the "Next step" arrows went in a
circle, pointed at a command that could not work, or never moved forward.
"""
import argparse
import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve  # noqa: E402
import terminalui  # noqa: E402


def make_server(directory, services=None, pieces=None):
    root = Path(directory)
    text = '[server]\nstart = "java -jar server.jar"\n'
    for name, command in (services or {}).items():
        text += f'\n[services.{name}]\ncommand = {command!r}\ncwd = "."\n'.replace("'", '"')
    (root / 'w4ve.toml').write_text(text)
    server = w4ve.Server(root)
    for pid, entry in (pieces or {}).items():
        server.state['pieces'][pid] = entry
    server.save_state()
    return w4ve.Server(root)


class PendingRestartTests(unittest.TestCase):
    def test_pending_clears_after_any_start_of_minecraft(self):
        # 4-nov: three restarts by hand and the board still said "waiting".
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory, pieces={'demo': {'version': '1', 'pending_restart': True}})
            since = server.state['pieces']['demo']['pending_since']
            game = {'name': 'server', 'state': 'running', 'ready': True, 'started_at': since - 5}
            w4ve.settle_pending(server, game)
            self.assertTrue(w4ve.Server(directory).state['pieces']['demo'].get('pending_restart'))
            game['started_at'] = since + 5
            w4ve.settle_pending(server, game)
            self.assertFalse(w4ve.Server(directory).state['pieces']['demo'].get('pending_restart'))
            self.assertNotIn('pending_since', w4ve.Server(directory).state['pieces']['demo'])

    def test_activation_row_points_to_restart_not_to_a_compound_command(self):
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory, pieces={'demo': {'version': '1', 'pending_restart': True}})
            game = {'name': 'server', 'state': 'running', 'ready': True,
                    'started_at': server.state['pieces']['demo']['pending_since'] - 1}
            rows = w4ve.status_board(server, processes=[game], guardian=True)
            row = next(r for r in rows if r['name'] == 'demo activation')
            self.assertEqual(row['repair'], 'w4ve restart')


class JourneyTests(unittest.TestCase):
    def test_answers_come_before_starting_anything(self):
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory, pieces={'demo': {'version': '1'}})
            with mock.patch.object(w4ve, 'missing_settings', side_effect=lambda s, pid: ['token']):
                rows = w4ve.status_board(server, processes=[], guardian=False)
                self.assertEqual(w4ve.journey_next(server, rows), 'w4ve configure demo')

    def test_everything_running_has_no_arrow(self):
        # An arrow back to `status` when all is green was the 4-nov circle.
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory, pieces={'demo': {'version': '1'}})
            game = {'name': 'server', 'state': 'running', 'ready': True, 'started_at': time.time()}
            rows = w4ve.status_board(server, processes=[game], guardian=True)
            self.assertIsNone(w4ve.journey_next(server, rows))

    def test_no_pieces_points_forward_to_the_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory)
            game = {'name': 'server', 'state': 'running', 'ready': True, 'started_at': time.time()}
            rows = w4ve.status_board(server, processes=[game], guardian=True)
            self.assertEqual(w4ve.journey_next(server, rows), 'w4ve search')

    def test_starting_is_a_wait_not_a_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory)
            game = {'name': 'server', 'state': 'starting', 'ready': None}
            rows = w4ve.status_board(server, processes=[game], guardian=True)
            self.assertEqual(w4ve.journey_next(server, rows), 'w4ve status --wait')
            self.assertEqual(rows[1]['kind'], 'wait')

    def test_status_and_doctor_never_send_each_other_round(self):
        with tempfile.TemporaryDirectory() as directory:
            make_server(directory, pieces={'demo': {'version': '1'}})
            game = {'name': 'server', 'state': 'running', 'ready': True, 'started_at': time.time()}
            client = mock.Mock(connected=mock.Mock(return_value=True),
                               call=mock.Mock(return_value={'ok': True, 'processes': [game]}))
            runtime = mock.Mock(Client=mock.Mock(return_value=client))
            arrows = []
            for command in ('status', 'doctor'):
                terminalui.Output.last_next = ''
                with mock.patch.object(w4ve, 'runtime_module', return_value=runtime), \
                        mock.patch.object(w4ve, 'load_index', return_value={'schema': 1, 'pieces': {}, 'profiles': {}}), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    w4ve.main(['--dir', directory, command])
                arrows.append(terminalui.Output.last_next)
            self.assertNotIn('status', arrows[1])
            self.assertNotIn('doctor', arrows[0])


class CommunityTests(unittest.TestCase):
    def test_a_1_21_build_is_offered_to_1_21_1(self):
        # 4-nov, real test: init recommends 1.21.1, the hub has builds for
        # 1.21/1.21.4/1.21.10, and join found nothing for the second server.
        import json as _json
        entry = {"version": "5.0.0", "sha256": "a" * 64, "url": "https://hub.test/dl/wavechat-5.0.0+1.21.jar"}
        manifest = {"1.21": entry, "1.21.4": dict(entry, url="https://hub.test/dl/x-1.21.4.jar"),
                    "1.21.10": dict(entry, url="https://hub.test/dl/x-1.21.10.jar")}
        server = mock.Mock(mc="1.21.1")
        with mock.patch.object(w4ve, "fetch", return_value=_json.dumps(manifest).encode()):
            found, why = w4ve._companion_for(server, "https://hub.test/dl/latest.json")
        self.assertIsNone(why)
        self.assertTrue(found[0].endswith("+1.21.jar"))
        server.mc = "1.20.4"
        with mock.patch.object(w4ve, "fetch", return_value=_json.dumps(manifest).encode()):
            found, why = w4ve._companion_for(server, "https://hub.test/dl/latest.json")
        self.assertIsNone(found)

    def test_the_client_index_also_lists_the_versions_a_jar_covers(self):
        import package
        self.assertEqual(package.covered_versions('>=1.21 <1.21.2'), ['1.21', '1.21.1'])
        self.assertEqual(package.covered_versions('1.21.4'), [])
        self.assertEqual(package.covered_versions('>=1.21 <1.22'), [])  # not one simple line: no guessing

    def test_a_community_server_without_the_mod_is_not_green(self):
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory)
            identity = Path(directory) / w4ve.IDENTITY_FILE
            identity.parent.mkdir(parents=True, exist_ok=True)
            identity.write_text('{"public_url": "https://hub.test"}')
            if os.name == 'posix':
                identity.chmod(0o600)
            game = {'name': 'server', 'state': 'running', 'ready': True, 'started_at': time.time()}
            rows = w4ve.status_board(server, processes=[game], guardian=True)
            community = [r for r in rows if r['name'] == 'Community']
            self.assertTrue(community and not community[0]['ok'], rows)


class LogbookTests(unittest.TestCase):
    def test_btw_notes_are_shown_by_status_and_kept_in_backups(self):
        # 4-nov: /btw wrote a file nobody ever opened.
        with tempfile.TemporaryDirectory() as directory:
            make_server(directory)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(w4ve.main(['--dir', directory, 'btw', 'reinicie', 'por', 'lag']), 0)
            notes = (Path(directory) / 'w4ve' / 'notes.md').read_text(encoding='utf-8')
            self.assertRegex(notes, r"- \d{4}-\d\d-\d\d \d\d:\d\d  \S+: reinicie por lag")
            client = mock.Mock(connected=mock.Mock(return_value=False))
            with mock.patch.object(w4ve, 'runtime_module', return_value=mock.Mock(Client=mock.Mock(return_value=client))), \
                    mock.patch.object(w4ve, 'load_index', return_value={'schema': 1, 'pieces': {}, 'profiles': {}}), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                w4ve.main(['--dir', directory, 'status'])
            self.assertIn('reinicie por lag', out.getvalue())
            kept = [str(p).replace('\\', '/') for p in w4ve.config_paths(w4ve.Server(directory))]
            self.assertTrue(any(p.endswith('w4ve/notes.md') for p in kept), kept)


class PieceWordsTests(unittest.TestCase):
    def test_a_piece_brings_its_own_spanish(self):
        # 4-nov: WaveChat's questions stayed in English with the CLI in Spanish.
        entry = {"i18n": {"es": {"Public address": "Dirección pública"}}}
        with mock.patch.dict(os.environ, {"W4VE_LANG": "es"}):
            w4ve.learn_piece_words(entry)
            self.assertEqual(terminalui.tr("Public address"), "Dirección pública")
        with mock.patch.dict(os.environ, {"W4VE_LANG": "en"}):
            self.assertEqual(terminalui.tr("Public address"), "Public address")


class ArrowTests(unittest.TestCase):
    def test_arrow_uses_the_launcher_while_the_shell_has_no_path(self):
        # 4-nov: `run` said "w4ve status" and the same shell said "command not found".
        with tempfile.TemporaryDirectory() as directory:
            launcher = Path(directory) / 'w4ve'
            launcher.write_text('#!/usr/bin/env python3\n')
            with mock.patch.object(w4ve.shutil, 'which', return_value=None), \
                    mock.patch.dict(os.environ, {}, clear=False), \
                    mock.patch.object(sys, 'argv', [str(launcher)]):
                os.environ.pop('W4VE_COMMAND', None)
                command = w4ve.runnable_here(Path.cwd().resolve(), 'w4ve status')
            self.assertEqual(command, f'{launcher} status')

    def test_the_printed_arrow_is_pasteable_not_just_the_helper(self):
        # The helper was right and the printed arrow was not wired to it.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as bin_dir:
            make_server(directory)
            launcher = Path(bin_dir) / 'w4ve'
            launcher.write_text('#!/usr/bin/env python3\n')
            terminalui.Output.last_next = ''
            client = mock.Mock(connected=mock.Mock(return_value=False))
            runtime = mock.Mock(Client=mock.Mock(return_value=client))
            cwd = os.getcwd()
            os.chdir(directory)
            try:
                with mock.patch.object(w4ve, 'runtime_module', return_value=runtime), \
                        mock.patch.object(w4ve.shutil, 'which', return_value=None), \
                        mock.patch.object(sys, 'argv', [str(launcher)]), \
                        mock.patch.dict(os.environ, {'W4VE_COMMAND': ''}), \
                        mock.patch.object(w4ve, 'load_index', return_value={'schema': 1, 'pieces': {}, 'profiles': {}}), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    w4ve.main(['status'])
            finally:
                os.chdir(cwd)
                terminalui.Output.runnable = staticmethod(lambda command: command)
            self.assertEqual(terminalui.Output.last_next, f'{launcher} run')

    def test_outside_the_server_folder_the_arrow_goes_there_never_to_init(self):
        # 4-nov: a command typed in ~ said "run w4ve init", and that made a
        # second server in the home folder.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as elsewhere:
            make_server(directory)
            with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': elsewhere}):
                w4ve.remember_server(Path(directory).resolve())
                terminalui.Output.last_next = ''
                cwd = os.getcwd()
                os.chdir(elsewhere)
                try:
                    with mock.patch.object(sys, 'argv', ['w4ve', 'install', 'x.w4ve']), \
                            contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                        with self.assertRaises(SystemExit):
                            w4ve.need_server(argparse.Namespace(dir=None))
                finally:
                    os.chdir(cwd)
            self.assertIn(f'cd {Path(directory).resolve()} && ', terminalui.Output.last_next)
            self.assertIn('install x.w4ve', terminalui.Output.last_next)
            self.assertNotIn('init', terminalui.Output.last_next)

    def test_a_busy_port_is_said_before_starting(self):
        import socket
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory)
            holder = socket.socket()
            holder.bind(('0.0.0.0', 0))
            holder.listen(1)
            try:
                port = holder.getsockname()[1]
                (Path(directory) / 'server.properties').write_text(f'server-port={port}\n')
                with mock.patch.object(w4ve, 'runtime_module', return_value=None):
                    self.assertIn(f'port {port} is already in use', w4ve.busy_port(server) or '')
            finally:
                holder.close()
            with mock.patch.object(w4ve, 'runtime_module', return_value=None):
                self.assertIsNone(w4ve.busy_port(server))

    def test_a_long_arrow_is_never_broken_over_two_lines(self):
        command = 'sudo apt update && sudo apt install python3-venv && /home/someone/.local/bin/w4ve prepare wavechat-hub --yes'
        stream = io.StringIO()
        terminalui.Output(stream, width=60).then(command)
        arrow_lines = [line for line in stream.getvalue().splitlines() if line.strip()][1:]
        self.assertEqual(len(arrow_lines), 1, stream.getvalue())
        self.assertTrue(arrow_lines[0].endswith(command))

    def test_enter_runs_the_next_step_at_a_terminal_only(self):
        # Asked 4-nov: the next step without copy and paste.
        args = argparse.Namespace(cli_command='status', yes=False)
        terminalui.Output.last_next = '/home/x/.local/bin/w4ve run'
        nexts = terminalui.Output.nexts - 1
        tty = mock.Mock(isatty=mock.Mock(return_value=True))
        with mock.patch.object(w4ve.sys, 'stdin', tty), mock.patch.object(w4ve.sys, 'stdout', tty), \
                mock.patch.object(w4ve, 'ask', return_value=True) as asked, \
                mock.patch.object(w4ve.os, 'execvp') as execvp, mock.patch.object(w4ve.os, 'name', 'posix'), \
                mock.patch.dict(os.environ, {'W4VE_NO_OFFER': ''}):
            w4ve.offer_next_step(args, nexts)
        asked.assert_called_once()
        execvp.assert_called_once_with('/bin/sh', ['/bin/sh', '-c', '/home/x/.local/bin/w4ve run'])
        # never for a placeholder, a script, or when nothing was printed
        for last, interactive, before in (('w4ve install <piece>', True, nexts),
                                          ('w4ve run', False, nexts),
                                          ('w4ve run', True, terminalui.Output.nexts)):
            terminalui.Output.last_next = last
            tty.isatty.return_value = interactive
            with mock.patch.object(w4ve.sys, 'stdin', tty), mock.patch.object(w4ve.sys, 'stdout', tty), \
                    mock.patch.object(w4ve, 'ask', return_value=True) as asked, \
                    mock.patch.object(w4ve.os, 'execvp') as execvp, mock.patch.object(w4ve.os, 'name', 'posix'):
                w4ve.offer_next_step(args, before)
            execvp.assert_not_called()

    def test_a_failed_command_never_points_at_its_own_help(self):
        with tempfile.TemporaryDirectory() as directory:
            make_server(directory)
            terminalui.Output.last_next = ''
            client = mock.Mock(connected=mock.Mock(return_value=False))
            runtime = mock.Mock(Client=mock.Mock(return_value=client))
            with mock.patch.object(w4ve, 'runtime_module', return_value=runtime), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                w4ve.main(['--dir', directory, 'start', 'wavechat-hub'])
            self.assertNotIn('--help', terminalui.Output.last_next)
            self.assertIn('w4ve run', terminalui.Output.last_next)

    def test_missing_venv_is_named_and_the_arrow_fixes_and_retries(self):
        # 4-nov: serviceprep knew; cmd_prepare said "check the declared packages".
        with tempfile.TemporaryDirectory() as directory:
            make_server(directory)
            reason = ValueError('this Python cannot create environments: the system needs python3-venv. '
                                'Install it with `sudo apt install python3-venv`')
            terminalui.Output.last_next = ''
            err = io.StringIO()
            with mock.patch('serviceprep.plan', return_value={'requirements': ['fastapi'], 'extras': []}), \
                    mock.patch('serviceprep.prepare', side_effect=reason), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                result = w4ve.main(['--dir', directory, 'prepare', 'hub', '--yes'])
            self.assertEqual(result, 1)
            self.assertIn('python3-venv', err.getvalue())
            self.assertIn('sudo apt install python3-venv', terminalui.Output.last_next)
            self.assertIn('sudo apt update && ', terminalui.Output.last_next)
            self.assertIn('prepare hub --yes', terminalui.Output.last_next)


@unittest.skipUnless(os.name == 'posix', 'the guardian is posix only')
class ReloadTests(unittest.TestCase):
    def test_a_service_installed_after_run_is_started_by_a_reload(self):
        # 4-nov: `w4ve start wavechat-hub` answered "no process called".
        rt = w4ve.runtime_module()
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory)
            guardian, _ = w4ve.runtime_pieces(server, rt)
            self.assertNotIn('hub', guardian.watched)
            sleeper = [sys.executable, '-c', 'import time; time.sleep(60)']
            (Path(directory) / 'w4ve.toml').write_text(
                '[server]\nstart = "java -jar server.jar"\n\n[services.hub]\ncommand = '
                + str(sleeper).replace("'", '"') + '\ncwd = "."\n')
            try:
                reply = guardian.handle({'cmd': 'reload'})
                self.assertTrue(reply['ok'], reply)
                self.assertEqual(reply['started'], ['hub'])
                self.assertIn('hub', guardian.watched)
                # and a second reload leaves the running one alone
                self.assertEqual(guardian.handle({'cmd': 'reload'})['started'], [])
                # gone from w4ve.toml: stopped and forgotten
                (Path(directory) / 'w4ve.toml').write_text('[server]\nstart = "java -jar server.jar"\n')
                self.assertEqual(guardian.handle({'cmd': 'reload'})['removed'], ['hub'])
                self.assertNotIn('hub', guardian.watched)
            finally:
                for proc in guardian.watched.values():
                    with contextlib.suppress(Exception):
                        proc.stop(1)


    def test_an_updated_piece_gets_its_running_service_restarted(self):
        # 4-nov: reinstalling the hub left the old process running with its
        # files replaced underneath; configure never reached a running service.
        rt = w4ve.runtime_module()
        with tempfile.TemporaryDirectory() as directory:
            sleeper = [sys.executable, '-c', 'import time; time.sleep(60)']
            (Path(directory) / 'w4ve.toml').write_text(
                '[server]\nstart = "java -jar server.jar"\n\n[services.hub]\ncommand = '
                + str(sleeper).replace("'", '"') + '\ncwd = "."\n')
            server = w4ve.Server(directory)
            guardian, _ = w4ve.runtime_pieces(server, rt)
            try:
                guardian.watched['hub'].start()
                first = guardian.watched['hub'].pid
                self.assertEqual(guardian.handle({'cmd': 'reload'})['restarted'], [])
                self.assertEqual(guardian.watched['hub'].pid, first)
                reply = guardian.handle({'cmd': 'reload', 'restart': ['hub']})
                self.assertEqual(reply['restarted'], ['hub'])
                self.assertNotEqual(guardian.watched['hub'].pid, first)
                self.assertEqual(guardian.watched['hub'].state, 'running')
            finally:
                for proc in guardian.watched.values():
                    with contextlib.suppress(Exception):
                        proc.stop(1)

    def test_stop_then_start_right_away_is_never_a_crash(self):
        # 4-nov, real test: `w4ve restart` started the new process before the
        # old one's exit was recorded, and that exit read as a crash of the new.
        rt = w4ve.runtime_module()
        with tempfile.TemporaryDirectory() as directory:
            make_server(directory)
            guardian = rt.Guardian(Path(directory), {})
            sleeper = [sys.executable, '-c', 'import time; time.sleep(60)']
            proc = guardian.add_service('svc', sleeper, Path(directory), restart='on-failure')
            try:
                for _ in range(3):
                    self.assertTrue(proc.start()[0])
                    time.sleep(0.5)
                    proc.stop(2)
                    self.assertEqual(proc.state, 'stopped')
                self.assertTrue(proc.start()[0])
                time.sleep(1.5)
                self.assertIn(proc.state, ('running', 'starting'))
                journal = (Path(directory) / 'w4ve/run/journal.log').read_text()
                self.assertNotIn('crashed', journal)
            finally:
                with contextlib.suppress(Exception):
                    proc.stop(1)

    def test_a_service_that_needs_the_api_gets_it_on_reload(self):
        # 4-nov: the hub, installed after `run`, found "W4VE identity service
        # unavailable" because the API only started with the guardian.
        rt = w4ve.runtime_module()
        with tempfile.TemporaryDirectory() as directory:
            server = make_server(directory)
            guardian, _ = w4ve.runtime_pieces(server, rt)
            self.assertIsNone(guardian.api)
            sleeper = [sys.executable, '-c', 'import time; time.sleep(60)']
            (Path(directory) / 'w4ve.toml').write_text(
                '[server]\nstart = "java -jar server.jar"\n\n[services.hub]\ncommand = '
                + str(sleeper).replace("'", '"') + '\ncwd = "."\nw4ve_api = "identity"\n')
            started = []
            def fake_start():
                guardian.api = mock.Mock()
                started.append(True)
                return True, 'started'
            try:
                with mock.patch.object(guardian, 'start_api', side_effect=fake_start),                         mock.patch.object(guardian, 'stop_api'):
                    reply = guardian.handle({'cmd': 'reload'})
                self.assertTrue(reply['ok'], reply)
                self.assertTrue(started, 'the API should have been started for the identity service')
            finally:
                for proc in guardian.watched.values():
                    with contextlib.suppress(Exception):
                        proc.stop(1)



class SameVersionInstallTests(unittest.TestCase):
    def test_an_install_that_installed_nothing_does_not_say_installed(self):
        # 20-dic, banco: "already installed" and then "✓ Installed" in green.
        with tempfile.TemporaryDirectory() as directory:
            make_server(directory)
            piece = str(Path(directory) / 'hub-1.0.0.w4ve')
            args = w4ve.build_parser().parse_args(['--dir', directory, 'install', piece, '-y'])
            out = io.StringIO()
            with mock.patch.object(w4ve, 'install_packages', return_value=0), \
                    mock.patch.object(w4ve, 'installation_card') as card, \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual(w4ve.cmd_install(args, {}), 0)
            said = ' '.join(out.getvalue().split())
            card.assert_not_called()
            self.assertIn('already here', said)
            self.assertIn('--force', said)

if __name__ == '__main__':
    unittest.main()
