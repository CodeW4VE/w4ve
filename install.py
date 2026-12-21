#!/usr/bin/env python3
"""Install a complete W4VE archive; activating it does not restart servers."""
import argparse
import hashlib
import json
import os
import re
import shutil
import shlex
import subprocess
import sys
import tarfile
import tempfile
import types
from pathlib import Path, PurePosixPath

REQUIRED = {"w4ve.py", "runtime.py", "package.py", "worker.py", "api.py",
            "piecesettings.py", "discover.py", "rcon.py", "pluginhost.py", "identity.py",
            "pairing.py", "gameevents.py", "serviceprep.py", "sourceprep.py", "httpprobe.py", "fixes.py", "sdk/conformance.py", "sdk/python/w4ve_plugin/__init__.py",
            "mcdr/__init__.py"}
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?")
# Filled from terminalui.py by build_distribution, never edited by hand.
EMBEDDED_UI = None


def terminal_ui(archive=None):
    """Use the same UI when this installer was downloaded on its own.

    Validate the entire archive before executing its UI module. Bootstrap has
    already checked the archive SHA256, and read_archive checks every member.
    """
    try:
        import terminalui
        return terminalui
    except ModuleNotFoundError:
        if EMBEDDED_UI is not None:
            code = EMBEDDED_UI
        elif archive is not None:
            _, files, _ = read_archive(archive)
            code = files['terminalui.py']
        else:
            return None
        module = types.ModuleType('w4ve_installer_ui')
        exec(compile(code, 'terminalui.py', 'exec'), module.__dict__)
        return module


def output(text='', *, error=False):
    ui = terminal_ui()
    stream = sys.stderr if error else sys.stdout
    if ui:
        ui.Output(stream).write(text)
    else:
        # A standalone installer can fail before it has a verified UI module.
        # This path deliberately has no terminal escapes or color codes.
        print(text, file=stream)


def default_bin_dir():
    home = Path.home().resolve()
    preferred = home / '.local/bin'
    entries = [Path(p).expanduser() for p in os.environ.get('PATH', '').split(os.pathsep) if p]
    if preferred in entries:
        return preferred
    for entry in entries:
        resolved = entry.resolve()
        if (resolved.is_relative_to(home) or resolved == Path('/usr/local/bin')) and entry.is_dir() and os.access(entry, os.W_OK):
            return entry
    return preferred


def setup_path(command):
    directory = str(Path(command).parent.resolve())
    if directory in os.environ.get('PATH', '').split(os.pathsep):
        return
    line = 'export PATH=' + shlex.quote(directory) + ':"$PATH"'
    home = Path.home()
    profiles = [home / '.profile']
    shell = Path(os.environ.get('SHELL', '')).name
    if shell in ('bash', 'zsh'):
        profiles.append(home / ('.bashrc' if shell == 'bash' else '.zshrc'))
    for profile in profiles:
        text = profile.read_text(encoding='utf-8') if profile.exists() else ''
        if line not in text.splitlines():
            with profile.open('a', encoding='utf-8') as stream:
                stream.write('\n# W4VE\n' + line + '\n')
    # Two short lines instead of one that ran off the edge (4-nov). The steps
    # below already use the full path while this shell has no PATH.
    output('New terminals find `w4ve` by themselves. To use it in this one too:')
    output('  ' + line)


MENU = (('What do you want to do?', None), ('', None),
        ('1) Create a new server', None),
        ('   A Fabric server ready to play. I ask for the version and the folder.', 'dim'),
        ('2) Use a server I already have', None),
        ('   I look at the folder you give me and show the plan. Nothing changes without your yes.', 'dim'),
        ('3) Nothing for now', None),
        ('   Later: w4ve init', 'dim'))


def first_steps(command, *, setup=None, server_dir=None, banner=None, updated=False):
    ui = terminal_ui()
    view = ui.Output() if ui else None
    terminal = None
    try:
        if sys.stdin.isatty():
            terminal = sys.stdin
        elif os.name != 'nt':
            try:
                terminal = open('/dev/tty', 'r+')
            except OSError:
                pass
        menu = terminal is not None and setup is None
        if view and banner:
            dim_code = ui.Palette.dim
            view.banner(banner, [(text, dim_code if style == 'dim' else None) for text, style in MENU]
                        if menu else ())
        if updated and setup in (None, 'none') and not server_dir:
            # 20-dic: `w4ve self-update` runs this with --setup none, and every
            # update ended in "Next step: w4ve init" beside a server that existed.
            # `w4ve restart` restarts Minecraft, not the guardian: it kept the
            # old version (seen on the banco, 20-dic).
            note = ('A running server keeps the old version until its guardian changes: '
                    '`w4ve run --take-over` in its folder.')
            if view:
                output(ui.Style.paint('  ' + note, ui.Palette.dim))
                view.card('W4VE updated', 'w4ve run --take-over')
            else:
                output('W4VE updated. ' + note)
            return 0
        if terminal is None and setup is None:
            if view:
                view.card('W4VE installed', 'w4ve init')
            else:
                output('Next: w4ve init   inspect or create a server; w4ve run   start it')
            return 0
        def answer(prompt, **options):
            if ui and hasattr(ui, 'read_line'):
                try:
                    return ui.read_line(prompt, infile=terminal, **options).strip()
                except EOFError:
                    return ''  # end of input, as before: the default
            sys.stdout.write(prompt)
            sys.stdout.flush()
            return terminal.readline().strip() if terminal else ''

        def show_menu():
            dim = (lambda text: ui.Style.paint(text, ui.Palette.dim)) if ui else (lambda text: text)
            for text, style in MENU:
                output(dim('  ' + text) if style == 'dim' else ('  ' + text if text else ''))

        if setup == 'none':
            if view:
                view.card('W4VE installed', 'w4ve init')
            return 0
        go_back = getattr(ui, 'GoBack', None) if ui else None
        from_menu = setup is None
        state = 'menu' if from_menu else 'folder'
        shown = bool(view and banner)
        # Menu, folder and init's first question are steps: Esc goes back one
        # (asked for on 4-nov), Esc at the menu leaves; W4VE stays installed.
        while True:
            try:
                if state == 'menu':
                    # Enter does what most people came for: a new server.
                    if not shown:
                        show_menu()
                    shown = False
                    prompt = view.prompt('', '1') if view else 'Choose [1]: '
                    choice = answer(prompt, default='1', options=('1', '2', '3'))
                    while choice not in ('', '1', '2', '3'):
                        output(view.mark('bad', 'Choose 1, 2 or 3; that option does not exist.') if view else 'Choose 1, 2 or 3.')
                        choice = answer(prompt, default='1', options=('1', '2', '3'))
                    setup = {'': 'create', '1': 'create', '2': 'adopt'}.get(choice, 'none')
                    if setup == 'none':
                        if view:
                            view.card('W4VE installed', 'w4ve init')
                        return 0
                    state = 'folder'
                folder = server_dir or answer(view.prompt('Server folder', '~/server', 'Any path; it is created if it does not exist.') if view else 'Server folder [~/server]: ',
                                              default='~/server', paths=True) or '~/server'
                argv = [str(command), '--dir', str(Path(folder).expanduser()), 'init']
                if setup == 'create':
                    argv.append('--create')
                output('Running: ' + shlex.join(argv))
                code = subprocess.run(argv, stdin=terminal or subprocess.DEVNULL,
                                      env={**os.environ, 'W4VE_BANNER_SHOWN': '1', 'W4VE_COMMAND': str(command)}).returncode
                if code == 3 and not server_dir:
                    continue  # Esc at init's first question: back to the folder
                return code
            except (KeyboardInterrupt, EOFError):
                output('')
                output('W4VE is installed; nothing else was changed. `w4ve init` starts from here.')
                return 130
            except Exception as exc:
                if go_back is None or not isinstance(exc, go_back):
                    raise
                if state == 'folder' and from_menu and not server_dir:
                    state = 'menu'
                    continue
                output('W4VE is installed; nothing else was changed. `w4ve init` starts from here.')
                return 0
            except (KeyboardInterrupt, EOFError):
                output('')
                output('W4VE is installed; nothing else was changed. `w4ve init` starts from here.')
                return 130
    finally:
        if terminal is not None and terminal is not sys.stdin:
            terminal.close()


def safe_name(name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError("unsafe distribution path")
    parts = PurePosixPath(name).parts
    if (PurePosixPath(name).is_absolute() or "/".join(parts) != name
            or any(part in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.-]+", part)
                   or part.endswith(".") for part in parts)):
        raise ValueError("unsafe distribution path: %s" % name)
    return name


def validate_manifest(manifest):
    if (not isinstance(manifest, dict) or type(manifest.get("schema")) is not int
            or manifest["schema"] != 1 or not isinstance(manifest.get("version"), str)
            or not VERSION_RE.fullmatch(manifest["version"])
            or not isinstance(manifest.get("files"), dict)):
        raise ValueError("unsupported distribution manifest")
    names = manifest["files"]
    for name, digest in names.items():
        safe_name(name)
        if name == "distribution.json" or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid distribution hash: %s" % name)
    if not REQUIRED <= names.keys():
        raise ValueError("incomplete runtime distribution")
    if any(str(parent) in names for name in names for parent in PurePosixPath(name).parents
           if str(parent) != "."):
        raise ValueError("file and directory paths conflict")
    return manifest["version"]


def validate_ui(files):
    """New runtimes need the UI; releases from before this change can roll back."""
    if 'terminalui.py' not in files and any(
            re.search(rb'(?m)^\s*(?:from\s+terminalui\s+import|import\s+terminalui\b)', files.get(name, b''))
            for name in ('w4ve.py', 'runtime.py')):
        raise ValueError('incomplete runtime distribution: terminalui.py is required')


def verified_release(release, expected_version=None):
    release = Path(release)
    if release.is_symlink() or release.parent.is_symlink():
        raise ValueError("release directories may not be symlinks")
    manifest_path = release / "distribution.json"
    if manifest_path.is_symlink():
        raise ValueError("release manifest may not be a symlink")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = validate_manifest(manifest)
    if expected_version is not None and version != expected_version:
        raise ValueError("installed version disagrees with manifest")
    for name, digest in manifest["files"].items():
        candidate = release / name
        if any(part.is_symlink() for part in (candidate, *candidate.parents)
               if part != release.parent):
            raise ValueError("installed release contains a symlink: %s" % name)
        if hashlib.sha256(candidate.read_bytes()).hexdigest() != digest:
            raise ValueError("installed release was modified: %s" % name)
    if 'terminalui.py' not in manifest['files']:
        validate_ui({name: (release / name).read_bytes() for name in ('w4ve.py', 'runtime.py')})
    return manifest


def read_archive(path):
    files = {}
    total = 0
    root = None
    with tarfile.open(path, "r:gz") as archive:
        for item in archive:
            safe_name(item.name)
            parts = PurePosixPath(item.name).parts
            if not item.isfile() or len(parts) < 2 or item.size < 0:
                raise ValueError("unsafe archive entry: %s" % item.name)
            if root is None:
                root = parts[0]
            elif root != parts[0]:
                raise ValueError("archive contains multiple roots")
            name = "/".join(parts[1:])
            if name in files:
                raise ValueError("duplicate archive entry: %s" % name)
            total += item.size
            if item.size > 16 * 1024 * 1024 or total > 64 * 1024 * 1024:
                raise ValueError("runtime archive exceeds size limit")
            files[name] = archive.extractfile(item).read()
    manifest = json.loads(files.pop("distribution.json"))
    version = validate_manifest(manifest)
    if root != "w4ve-" + version:
        raise ValueError("archive root disagrees with manifest")
    if set(files) != set(manifest["files"]) or not REQUIRED <= set(files):
        raise ValueError("incomplete runtime distribution")
    for name, data in files.items():
        if hashlib.sha256(data).hexdigest() != manifest["files"][name]:
            raise ValueError("hash mismatch: %s" % name)
    validate_ui(files)
    return version, files, manifest


def activate(release, bin_dir):
    # A normal directory, rather than zipimport: workers execute the SDK and
    # conformance scripts as real files in their own Python processes.
    verified_release(release)
    release, bin_dir = Path(release).resolve(), Path(bin_dir).resolve()
    bin_dir.mkdir(parents=True, exist_ok=True)
    launcher = ("#!%s\nimport sys\nsys.path.insert(0, %r)\n"
                "from w4ve import main\nraise SystemExit(main())\n"
                % (sys.executable, str(release)))
    fd, temporary = tempfile.mkstemp(prefix=".w4ve-", dir=bin_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(launcher)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o755)
        os.replace(temporary, bin_dir / "w4ve")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return bin_dir / "w4ve"


def install(archive, prefix, bin_dir):
    version, files, manifest = read_archive(archive)
    prefix = Path(prefix).resolve()
    prefix.mkdir(parents=True, exist_ok=True)
    release = prefix / "releases" / version
    if release.parent.is_symlink() or release.is_symlink():
        raise ValueError("release directories may not be symlinks")
    release.parent.mkdir(parents=True, exist_ok=True)
    if release.exists():
        if verified_release(release, version) != manifest:
            raise ValueError("version already installed with different contents; use a new version")
    else:
        staging = Path(tempfile.mkdtemp(prefix=".install-", dir=release.parent))
        try:
            for name, data in files.items():
                destination = staging / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                destination.chmod(0o755 if name.endswith(".sh") else 0o644)
            (staging / "distribution.json").write_text(json.dumps(manifest), encoding="utf-8")
            os.replace(staging, release)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    return activate(release, bin_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--archive", type=Path)
    choice.add_argument("--rollback", help="activate an already installed version")
    parser.add_argument("--prefix", type=Path, default=Path.home() / ".local/share/w4ve")
    parser.add_argument("--bin-dir", type=Path, default=default_bin_dir())
    parser.add_argument('--setup', choices=('create', 'adopt', 'none'), help='choose the first-step action without a menu')
    parser.add_argument('--server-dir', help='folder to initialize')
    parser.add_argument('--no-path', action='store_true', help='keep shell profiles unchanged (for self-update)')
    args = parser.parse_args()
    try:
        ui = terminal_ui(args.archive)
        if ui:
            # Reuse this verified module in helpers of a standalone installer.
            sys.modules.setdefault('terminalui', ui)
        view = ui.Output() if ui else None
        fresh = not (args.bin_dir / 'w4ve').exists()
        progress = ui.Progress('Installing W4VE', 3, 4, view) if ui else None
        if progress:
            progress.update(0)
        if args.archive:
            command = install(args.archive, args.prefix, args.bin_dir)
        else:
            if not VERSION_RE.fullmatch(args.rollback):
                raise ValueError("invalid rollback version")
            release = args.prefix / "releases" / args.rollback
            verified_release(release, args.rollback)
            command = activate(release, args.bin_dir)
        if progress:
            progress.update(100)
            progress.finish()
            activated = ui.Progress('Activating the command', 4, 4, view)
            activated.update(100)
            activated.finish()
        output("W4VE installed: %s" % command)
        if not args.no_path:
            setup_path(command)
        version = None
        if view and args.archive and fresh:
            # Read the release manifest only when available (fixtures can mock install).
            try:
                version = read_archive(args.archive)[0]
            except OSError:
                version = 'ready'
        return first_steps(command, setup=args.setup, server_dir=args.server_dir, banner=version, updated=not fresh)
    except (OSError, ValueError, KeyError, tarfile.TarError) as exc:
        output("W4VE installation refused: %s" % exc, error=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
