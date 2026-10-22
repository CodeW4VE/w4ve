"""Host driver: run check_community.py in a disposable, network-none container.

For the prepared QA folder on the test machine only. It installs nothing on
the host, pulls no image, publishes no port and mounts no production file.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

BASE = Path('/opt/w4ve-portability-qa-20261013')
ROOT = BASE / 'community-qa-20261022/e2e'
LIVE = BASE / 'bridge-hub-live-20261016'
RUNS = tuple('community-' + letter for letter in 'abcdefghijklmnopqrstuvwxyz')
INPUTS = ('install.py', 'w4ve-0.5.0.tar.gz', 'wavechat-server.w4ve', 'game.zip', 'fabric-api.jar',
          'bridge.jar', 'check_community.py', 'community_actors.cjs', 'qa-tls.key', 'qa-tls.crt',
          'qa-trust.p12')


def start_nginx(work, name):
    """A real nginx in the QA container's own network namespace (no network
    of its own), reading only the files the driver wrote."""
    proxy = name + '-nginx'
    subprocess.run(['docker', 'run', '-d', '--name', proxy, '--network', 'container:' + name,
                    '--user', '65534:65534', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
                    '--read-only', '--tmpfs', '/tmp:rw,size=32m', '--memory', '128m', '--pids-limit', '32',
                    '--mount', 'type=bind,source=%s,target=/qa,readonly' % work,
                    '--mount', 'type=bind,source=%s,target=/qa/inputs,readonly' % (ROOT / 'inputs'),
                    '--entrypoint', 'nginx', 'nginx:1.27.5-alpine',
                    '-c', '/qa/work/nginx.conf', '-g', 'daemon off;'],
                   check=True, capture_output=True, timeout=30)
    return proxy


def run(label, proxy=""):
    if label not in RUNS or ROOT.resolve() != ROOT:
        raise ValueError('use an explicit isolated QA run label')
    work = ROOT / label
    if work.exists():
        raise ValueError('refusing to overwrite a previous QA run')
    inputs = ROOT / 'inputs'
    for name in INPUTS:
        if not (inputs / name).is_file() or (inputs / name).is_symlink():
            raise ValueError('missing ordinary QA input: ' + name)
    work.mkdir(mode=0o700)
    os.chown(work, 65534, 65534)
    manifest = {'inputs': {name: hashlib.sha256((inputs / name).read_bytes()).hexdigest() for name in INPUTS}}
    (work / 'inputs.json').write_text(json.dumps(manifest, sort_keys=True, indent=2))
    name = 'w4ve-community-qa-' + uuid.uuid4().hex[:12]
    command = ['docker', 'run', '-d', '--name', name, '--network', 'none', '--user', '65534:65534',
               '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--read-only',
               '--tmpfs', '/tmp:rw,exec,nosuid,size=384m', '--memory', '3g', '--cpus', '3', '--pids-limit', '320',
               '--hostname', 'w4ve-qa', '--add-host', 'w4ve-qa:127.0.0.1',
               '--env', 'PYTHONPATH=/qa-deps', '--env', 'NODE_EXTRA_CA_CERTS=/qa/inputs/qa-tls.crt',
               '--env', 'QA_PROXY=' + proxy, '--workdir', '/qa']
    mounts = [(work, '/qa', False), (inputs, '/qa/inputs', True),
              (BASE / 'fabric-20261014/jre-21', '/qa/jre', True), (BASE / 'deps', '/qa-deps', True),
              (LIVE / 'node', '/qa/node', True),
              (LIVE / 'tools/node-dist/node-v22.23.3-linux-x64', '/qa-node', True)]
    for source, target, readonly in mounts:
        command += ['--mount', 'type=bind,source=%s,target=%s%s' % (source, target, ',readonly' if readonly else '')]
    command += ['python:3.11.14-slim', 'python', '/qa/inputs/check_community.py']
    subprocess.run(command, check=True, capture_output=True, timeout=30)
    nginx = None
    try:
        if proxy == 'nginx':
            deadline = time.monotonic() + 300
            while not (work / 'work/nginx.signal').exists():
                if time.monotonic() > deadline:
                    raise AssertionError('the driver never asked for nginx')
                time.sleep(1)
            nginx = start_nginx(work, name)
        deadline = time.monotonic() + 420
        while not (work / 'work/ready.signal').exists():
            state = subprocess.run(['docker', 'inspect', '--format', '{{.State.Running}}', name],
                                   check=True, capture_output=True, text=True, timeout=10)
            if state.stdout.strip() != 'true' or time.monotonic() > deadline:
                raise AssertionError('QA servers/hub did not become ready; inspect QA logs')
            time.sleep(1)
        with (work / 'actors.log').open('w') as log:
            subprocess.run(['docker', 'exec', '--user', '65534:65534', name,
                            '/qa-node/bin/node', '/qa/inputs/community_actors.cjs'],
                           stdout=log, stderr=log, timeout=220)
        result = subprocess.run(['docker', 'wait', name], check=True, capture_output=True, text=True, timeout=240)
        if result.stdout.strip() != '0':
            raise AssertionError('QA community driver did not exit cleanly')
        return json.loads((work / 'work/result.json').read_text())
    finally:
        output = subprocess.run(['docker', 'logs', name], capture_output=True, text=True, timeout=15)
        (work / 'driver.log').write_text(output.stdout + output.stderr)
        if nginx:
            logged = subprocess.run(['docker', 'logs', nginx], capture_output=True, text=True, timeout=15)
            (work / 'nginx.log').write_text(logged.stdout + logged.stderr)
            subprocess.run(['docker', 'rm', '-f', nginx], check=True, capture_output=True, timeout=30)
        # Only the exact container created above; fixture files stay for inspection.
        subprocess.run(['docker', 'rm', '-f', name], check=True, capture_output=True, timeout=30)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', choices=RUNS, required=True)
    parser.add_argument('--proxy', choices=('', 'nginx'), default='')
    arguments = parser.parse_args()
    print(json.dumps(run(arguments.run, arguments.proxy), sort_keys=True))
