#!/bin/sh
# Install W4VE in one line:
#
#   curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh
#
# It downloads the newest release (or W4VE_VERSION=0.6.0 for a given one),
# checks its SHA256, and hands it to install.py, which checks every file in
# it again. It installs for this user only, needs no root, and touches
# nothing outside ~/.local unless W4VE_PREFIX / W4VE_BIN say otherwise.
# Reuse a writable directory on PATH when possible; otherwise save PATH in
# the shell profile and print the command for the current parent shell.
set -eu

if ! command -v python3 >/dev/null 2>&1; then
    echo "W4VE needs Python 3.11 or newer, and there is no python3 here." >&2
    echo "Debian/Ubuntu: sudo apt install python3   Fedora: sudo dnf install python3" >&2
    exit 1
fi

exec python3 - "$@" <<'PYTHON'
import hashlib, json, os, runpy, subprocess, sys, tempfile, urllib.request
from pathlib import Path

# Piped, Python would hold its own lines back and print them after install.py's.
sys.stdout.reconfigure(line_buffering=True)
if sys.version_info < (3, 11):
    sys.exit("W4VE needs Python 3.11 or newer, this is %d.%d." % sys.version_info[:2])
if sys.platform.startswith("win"):
    sys.exit("W4VE runs on Linux. On Windows, use a Linux VM or container.")

REPO = "https://api.github.com/repos/CodeW4VE/w4ve/releases"
wanted = os.environ.get("W4VE_VERSION", "").lstrip("v")
prefix = Path(os.environ.get("W4VE_PREFIX") or Path.home() / ".local/share/w4ve")
bin_dir = Path(os.environ.get("W4VE_BIN") or Path.home() / ".local/bin")
view = ui = None

def abort(message):
    if ui:
        output = ui.Output(sys.stderr)
        output.write(output.mark('bad', message))
        output.next('curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh')
    else:
        print('W4VE error: ' + message, file=sys.stderr)
    raise SystemExit(1)

def get(url, progress=None):
    request = urllib.request.Request(url, headers={"User-Agent": "w4ve-get"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            chunks, received = [], 0
            total = int(getattr(response, 'headers', {}).get('Content-Length') or 0)
            while True:
                block = response.read(65536)
                if not block:
                    break
                chunks.append(block)
                received += len(block)
                if progress:
                    progress.update(received * 100 / total if total else None,
                                    detail='%d KiB' % (received // 1024))
            return b''.join(chunks)
    except (OSError, ValueError) as err:
        if progress:
            progress.finish()
        abort('Could not download W4VE: %s' % err)

try:
    release = json.loads(get(REPO + ("/tags/v" + wanted if wanted else "/latest")))
except Exception as err:
    sys.exit("Cannot ask GitHub for the W4VE release: %s" % err)
version = release["tag_name"].lstrip("v")
assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
archive = "w4ve-%s.tar.gz" % version
for name in (archive, archive + ".sha256", "install.py"):
    if name not in assets:
        sys.exit("The W4VE %s release has no %s, so it cannot be installed this way." % (version, name))

with tempfile.TemporaryDirectory(prefix="w4ve-get-") as work:
    work = Path(work)
    (work / 'install.py').write_bytes(get(assets['install.py']))
    installer = runpy.run_path(str(work / 'install.py'))
    ui = installer.get('terminal_ui', lambda: None)()
    view = ui.Output() if ui else None
    progress = ui.Progress('Downloading W4VE ' + version, 1, 4, view) if ui else None
    if progress:
        progress.update(0)
    else:
        print('[1/4] Downloading W4VE %s' % version)
    try:
        (work / archive).write_bytes(get(assets[archive], progress))
        (work / (archive + '.sha256')).write_bytes(get(assets[archive + '.sha256']))
        if progress:
            progress.update(100)
    finally:
        if progress:
            progress.finish()
    checked = ui.Progress('Checking archive checksum', 2, 4, view) if ui else None
    if checked:
        checked.update(0)
    expected = (work / (archive + ".sha256")).read_text().split()[0]
    if hashlib.sha256((work / archive).read_bytes()).hexdigest() != expected:
        if checked:
            checked.finish()
        abort("%s does not match its SHA256. Nothing was installed." % archive)
    if checked:
        checked.update(100)
        checked.finish()
    else:
        print("[2/4] Archive checksum verified")
    if not os.environ.get('W4VE_BIN') and 'default_bin_dir' in installer:
        # Releases before 0.6.0 (W4VE_VERSION=0.5.0) do not have it: keep ~/.local/bin.
        bin_dir = installer['default_bin_dir']()
    # The heredoc supplies Python's source. Give the installer the terminal
    # back so its setup menu and the server setup it launches can read input.
    try:
        terminal = open('/dev/tty', 'rb')
    except OSError:
        terminal = None
    try:
        result = subprocess.run([sys.executable, str(work / "install.py"), "--archive",
                                 str(work / archive), "--prefix", str(prefix),
                                 "--bin-dir", str(bin_dir), *sys.argv[1:]], stdin=terminal)
    finally:
        if terminal is not None:
            terminal.close()
    if result.returncode:
        sys.exit(result.returncode)
    prefix.mkdir(parents=True, exist_ok=True)
    (prefix / "install.py").write_bytes((work / "install.py").read_bytes())

# install.py already printed the selected next step (or noninteractive help).
PYTHON
