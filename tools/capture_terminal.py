"""Reproducible CLI transcripts, isolated files and simulated external systems.

Network, downloads and guardian processes are fixtures. CLI rendering, settings,
pairing and command dispatch are real. No server or production is contacted.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import w4ve
import install
import pairing


class Terminal(io.StringIO):
    def reconfigure(self, **kwargs):
        pass

    def isatty(self):
        return True


class Pipe(Terminal):
    def isatty(self):
        return False


def capture(destination, phase, width, color):
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='w4ve-appearance-') as temporary:
        root = Path(temporary) / 'server'
        root.mkdir()
        (root / 'w4ve.toml').write_text('[server]\nkind="server"\nmc="1.21.1"\ngame_dir="."\nstart="java -jar fabric-server-launch.jar nogui"\n', encoding='utf-8')
        (root / 'server.properties').write_text('server-ip=192.0.2.5\nserver-port=25565\n', encoding='utf-8')
        (root / 'mods').mkdir()
        (root / 'mods/wavechat-fixture.jar').write_bytes(b'fixture, never executed')
        index = root / 'index.json'
        index.write_text(json.dumps({'schema': 1, 'pieces': {}, 'profiles': {}}), encoding='utf-8')
        server = w4ve.Server(root)
        spec = {'audience': 'wavechat', 'enabled_setting': 'native_chat', 'url_setting': 'public_url',
                'consumer_config': 'w4ve/service/chat/native.json', 'issuer_config': 'config/wavechat/w4ve-identity.json',
                'resources': [{'id': 'channel:general', 'name': 'General', 'operations': ['chat.read', 'chat.publish']}]}
        server.state['pieces']['wavechat-server'] = {'version': '5.0.0', 'pairing': spec,
                'settings': [{'name': 'native_chat', 'type': 'bool', 'default': True, 'help': 'Share chat with the community.'},
                             {'name': 'public_url', 'type': 'url', 'required': True, 'help': 'Where players connect to community chat.'}]}
        server.save_state()
        server.write_settings('wavechat-server', {'native_chat': True, 'public_url': 'https://chat.example.test'}, w4ve.declarations_for(server, 'wavechat-server'), 'wavechat-server')
        pairing.configure(server, 'wavechat-server', spec, server.settings_of('wavechat-server'))
        from tools.build_distribution import build
        archive = build(ROOT, root / 'distribution')

        def cli(*args):
            return w4ve.main(['--index', str(index), '--dir', str(root), *args])

        def fresh_init():
            def download(url, dest, *args, **kwargs):
                dest.write_bytes(b'fixture launcher, never executed')
                state = getattr(w4ve, '_download_task', None)
                if state and getattr(state, 'current', None):
                    state.current.update(100)
                return 'fixture-digest', None
            with mock.patch.object(w4ve, 'fabric_launcher_url', return_value=('https://fixture.test/launcher', '0.19.5')), mock.patch.object(w4ve, 'download', side_effect=download):
                return w4ve.main(['--dir', str(root / 'new-server'), 'init', '--create', '--mc', '1.21.1', '--memory', '2', '--accept-eula', '-y'])

        def installer():
            with mock.patch.object(sys, 'argv', ['install.py', '--archive', str(archive), '--prefix', str(root / 'installed'), '--bin-dir', str(root / 'bin'), '--setup', 'none', '--no-path']):
                return install.main()

        def bootstrap():
            payloads = {'https://fixture.test/' + archive.name: archive.read_bytes(),
                        'https://fixture.test/' + archive.name + '.sha256': archive.with_name(archive.name + '.sha256').read_bytes(),
                        'https://fixture.test/install.py': (archive.parent / 'install.py' if (archive.parent / 'install.py').exists() else ROOT / 'install.py').read_bytes()}
            release = {'tag_name': 'v' + w4ve.VERSION,
                       'assets': [{'name': url.rsplit('/', 1)[-1], 'browser_download_url': url} for url in payloads]}
            def fetch(request, **kwargs):
                data = payloads.get(request.full_url, json.dumps(release).encode())
                response = io.BytesIO(data)
                response.headers = {'Content-Length': str(len(data))}
                return response
            def run(argv, **kwargs):
                with mock.patch.object(sys, 'argv', argv[1:]):
                    return argparse.Namespace(returncode=install.main())
            code = (ROOT / 'get.sh').read_text(encoding='utf-8').split("<<'PYTHON'\n", 1)[1].rsplit('\nPYTHON', 1)[0]
            with mock.patch.object(sys, 'argv', ['get.sh', '--setup', 'none', '--no-path']), \
                    mock.patch.object(sys, 'platform', 'linux'), \
                    mock.patch.object(w4ve.urllib.request, 'urlopen', side_effect=fetch), \
                    mock.patch.object(install.subprocess, 'run', side_effect=run), \
                    mock.patch.dict(os.environ, {'W4VE_PREFIX': str(root / 'bootstrap'), 'W4VE_BIN': str(root / 'bootstrap-bin')}):
                exec(compile(code, 'get.sh:python', 'exec'), {'__name__': '__capture__'})

        def questions():
            answers = iter(['invalid url', '', ''])
            def answer(prompt):
                value = next(answers)
                print(prompt + value)
                return value
            with mock.patch.object(sys.stdin, 'isatty', return_value=True), mock.patch('builtins.input', side_effect=answer):
                return cli('configure', 'wavechat-server', '--all')

        def package_install():
            with mock.patch.object(w4ve, 'install_one', side_effect=lambda *a, **k: (True, w4ve.Out.ok('installed') + ' WaveChat 5.0.0 (fixture download)')):
                return cli('install', 'wavechat-server', '-y')

        def joining():
            target = root / 'guest'
            target.mkdir()
            (target / 'w4ve.toml').write_text('[server]\nkind="server"\nmc="1.21.1"\ngame_dir="."\n', encoding='utf-8')
            (target / 'mods').mkdir()
            (target / 'mods/wavechat-fixture.jar').write_bytes(b'fixture')
            identity = {'schema': 1, 'owner': 'wavechat-server', 'audience': 'wavechat', 'community': 'fixture-community', 'instance': 'fixture-instance', 'secret': 'fixture-private', 'public_url': 'https://chat.example.test'}
            response = mock.MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps({'identity': identity, 'name': 'guest', 'channel': 'general'}).encode()
            import sourceprep
            with mock.patch.object(sourceprep, 'ensure_fabric_api'), mock.patch.object(w4ve.urllib.request, 'urlopen', return_value=response):
                return w4ve.main(['--dir', str(target), 'join', 'https://chat.example.test', 'W4-7K2P-9QXM'])

        def running():
            process = mock.Mock(ready=True)
            process.status.return_value = {'name': 'server', 'state': 'running', 'ready': True}
            guardian = mock.Mock(watched={'server': process}, timers=[], stopping=mock.Mock())
            def run(**kwargs):
                guardian.on_server_ready()
                return 0, 'server stopped cleanly (fixture process)'
            guardian.run = run
            with mock.patch.object(w4ve, 'need_runtime', return_value=mock.Mock()), mock.patch.object(w4ve, 'runtime_pieces', return_value=(guardian, ['java'])), mock.patch.object(sys, 'stdin', io.StringIO()):
                return cli('run')

        cases = {'get.sh': bootstrap, 'install.py': installer, 'init': fresh_init, 'install': package_install,
                 'configure': lambda: cli('configure', 'wavechat-server', '--set', 'public_url=https://chat.example.test'),
                 'configure-questions': questions,
                 'join': joining, 'community': lambda: cli('community', 'invite', 'guest'),
                 'run': running, 'status': lambda: cli('status'), 'doctor': lambda: cli('doctor'),
                 'errors': lambda: cli('join', 'https://chat.example.test', 'invalid')}
        for name, function in cases.items():
            stream = Terminal() if color else Pipe()
            env = {'COLUMNS': str(width), 'TERM': 'xterm-256color', 'COLORTERM': ''}
            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.dict(os.environ, env))
                if color:
                    os.environ.pop('NO_COLOR', None)
                else:
                    stack.enter_context(mock.patch.dict(os.environ, {'NO_COLOR': '1'}))
                stack.enter_context(contextlib.redirect_stdout(stream))
                stack.enter_context(contextlib.redirect_stderr(stream))
                stack.enter_context(mock.patch.object(w4ve.Out, 'enabled', color))
                stack.enter_context(mock.patch.object(w4ve, 'runtime_module', return_value=None))
                stack.enter_context(mock.patch.object(w4ve, 'java_on_path', return_value=21))
                health = w4ve.community_health
                stack.enter_context(mock.patch.object(w4ve, 'community_health', side_effect=lambda server: health(server, probe=lambda hub: 'fixture hub offline')))
                from identity import Authority
                stack.enter_context(mock.patch.object(Authority, 'invite_server', return_value={'code': 'W4-7K2P-9QXM'}))
                function()
            text = stream.getvalue().replace(str(root), '/qa/server').replace(str(root).replace('\\', '/'), '/qa/server')
            (destination / f'{phase}-{name}-{width}.{"ansi" if color else "txt"}').write_text(text, encoding='utf-8', newline='\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--phase', required=True)
    args = parser.parse_args()
    for width in (60, 80, 120):
        for color in (False, True):
            capture(args.out, args.phase, width, color)
