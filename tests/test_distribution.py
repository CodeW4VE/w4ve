"""Exercise the built archive and activation, including refusal before mutation."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
import contextlib
from unittest import mock

import install
from tools.build_distribution import build

ROOT = Path(__file__).resolve().parents[1]


class DistributionTests(unittest.TestCase):
    def test_every_module_of_the_runtime_ships(self):
        # community.py was left out once: a git checkout had it, the release
        # would not have, and only people installing with get.sh would notice.
        sys.path.insert(0, str(ROOT / 'tools'))
        import build_distribution
        loose = {p.name for p in ROOT.glob('*.py')} - {'install.py'}
        self.assertEqual(loose - set(build_distribution.MODULES), set())

    def test_rollback_still_accepts_a_legacy_release_without_terminalui(self):
        release = self.prefix / 'releases/0.0.1'
        files = {name: b'# legacy fixture\n' for name in install.REQUIRED}
        files['w4ve.py'] = b'def main():\n    print("legacy runtime")\n    return 0\n'
        for name, data in files.items():
            path = release / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        manifest = {'schema': 1, 'version': '0.0.1', 'files': {
            name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
        (release / 'distribution.json').write_text(json.dumps(manifest), encoding='utf-8')
        launcher = install.activate(release, self.bin)
        result = subprocess.run([sys.executable, str(launcher)], cwd=self.work,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('legacy runtime', result.stdout)

    def test_new_runtime_without_its_ui_is_rejected_even_with_matching_hashes(self):
        def remove_ui(entries):
            result = []
            for name, data in entries:
                if name.endswith('/terminalui.py'):
                    continue
                if name.endswith('/distribution.json'):
                    manifest = json.loads(data)
                    manifest['files'].pop('terminalui.py')
                    data = json.dumps(manifest).encode()
                result.append((name, data))
            return result
        self.reject(self.rewritten(remove_ui))

    def test_bootstrap_download_failure_has_no_traceback_or_escapes(self):
        release = {'tag_name': 'v0.6.0', 'assets': [
            {'name': name, 'browser_download_url': 'https://fixture.test/' + name}
            for name in ('w4ve-0.6.0.tar.gz', 'w4ve-0.6.0.tar.gz.sha256', 'install.py')]}
        class Stream(io.StringIO):
            def reconfigure(self, **kwargs):
                pass
        code = (ROOT / 'get.sh').read_text(encoding='utf-8').split("<<'PYTHON'\n", 1)[1].rsplit('\nPYTHON', 1)[0]
        with contextlib.redirect_stdout(Stream()), contextlib.redirect_stderr(Stream()) as errors, \
                mock.patch.object(sys, 'platform', 'linux'), \
                mock.patch.object(sys, 'argv', ['get.sh']), \
                mock.patch('urllib.request.urlopen', side_effect=[io.BytesIO(json.dumps(release).encode()), OSError('fixture offline')]):
            with self.assertRaises(SystemExit) as caught:
                exec(compile(code, 'get.sh:python', 'exec'), {'__name__': '__capture__'})
        self.assertEqual(caught.exception.code, 1)
        self.assertIn('Could not download W4VE', errors.getvalue())
        self.assertNotIn('Traceback', errors.getvalue())
        self.assertNotIn('\033', errors.getvalue())

    def run_bootstrap(self, tty):
        """get.sh's Python with the release served from self.archive; returns run()'s stdin."""
        name = self.archive.name
        version = name[len('w4ve-'):-len('.tar.gz')]
        blobs = {'https://fixture.test/' + name: self.archive.read_bytes(),
                 'https://fixture.test/' + name + '.sha256':
                     (hashlib.sha256(self.archive.read_bytes()).hexdigest() + '  ' + name + '\n').encode(),
                 'https://fixture.test/install.py': (self.archive.parent / 'install.py').read_bytes()}
        release = {'tag_name': 'v' + version, 'assets': [
            {'name': url.rsplit('/', 1)[1], 'browser_download_url': url} for url in blobs]}
        def urlopen(request, timeout=None):
            url = request.full_url
            return io.BytesIO(json.dumps(release).encode() if 'api.github.com' in url else blobs[url])
        class Stream(io.StringIO):
            def reconfigure(self, **kwargs):
                pass
        opened = []
        def fake_open(path, *args, **kwargs):
            if path == '/dev/tty':
                if tty is None:
                    raise OSError(6, 'No such device or address')
                opened.append(tty)
                return tty
            return open(path, *args, **kwargs)
        seen = {}
        def run(command, **kwargs):
            seen['stdin'] = kwargs.get('stdin')
            seen['closed_during_run'] = getattr(kwargs.get('stdin'), 'closed', None)
            return subprocess.CompletedProcess(command, 0)
        code = (ROOT / 'get.sh').read_text(encoding='utf-8').split("<<'PYTHON'\n", 1)[1].rsplit('\nPYTHON', 1)[0]
        env = {'W4VE_PREFIX': str(self.prefix), 'W4VE_BIN': str(self.bin)}
        with contextlib.redirect_stdout(Stream()), contextlib.redirect_stderr(Stream()), \
                mock.patch.object(sys, 'platform', 'linux'), \
                mock.patch.object(sys, 'argv', ['get.sh']), \
                mock.patch.dict('os.environ', env), \
                mock.patch('urllib.request.urlopen', side_effect=urlopen), \
                mock.patch('subprocess.run', side_effect=run):
            exec(compile(code, 'get.sh:python', 'exec'), {'__name__': '__capture__', 'open': fake_open})
        return seen, opened

    def test_bootstrap_hands_the_terminal_to_the_installer(self):
        # curl | sh: Python's own stdin is the heredoc, already read to the end.
        # Without the terminal the setup menu could never read an answer.
        tty = io.BytesIO(b'')
        seen, opened = self.run_bootstrap(tty)
        self.assertIs(seen['stdin'], tty)
        self.assertFalse(seen['closed_during_run'])
        self.assertTrue(tty.closed)

    def test_bootstrap_without_a_terminal_keeps_its_stdin(self):
        # Docker, CI, systemd: no /dev/tty, and that is not an error.
        seen, opened = self.run_bootstrap(None)
        self.assertIsNone(seen['stdin'])
        self.assertEqual(opened, [])

    def test_standalone_installer_loads_the_verified_shared_ui(self):
        installer = self.work / 'install.py'
        installer.write_bytes((ROOT / 'install.py').read_bytes())
        result = subprocess.run([sys.executable, '-I', str(installer), '--archive', str(self.archive),
                                 '--prefix', str(self.prefix), '--bin-dir', str(self.bin),
                                 '--no-path', '--setup', 'none'], cwd=self.work,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count('docs.w4ve.xyz'), 1)
        self.assertNotIn('\033', result.stdout)
        self.assertIn('Next step:', result.stdout)
        self.assertIn('w4ve init', result.stdout)

    def test_generated_installer_has_the_canonical_ui_without_the_archive(self):
        installer = self.archive.parent / 'install.py'
        result = subprocess.run([sys.executable, '-I', '-c',
            'import runpy; n=runpy.run_path(' + repr(str(installer)) + '); '
            'ui=n["terminal_ui"](); assert ui; ui.Output().card("Ready", "w4ve init")'],
            cwd=self.work, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('w4ve init', result.stdout)
        self.assertNotIn('\033', result.stdout)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.archive = build(ROOT, self.work / "build")
        self.version, self.files, self.manifest = install.read_archive(self.archive)
        self.prefix, self.bin = self.work / "runtime", self.work / "bin"

    def rewritten(self, mutate):
        entries = []
        with tarfile.open(self.archive) as archive:
            for item in archive:
                entries.append((item.name, archive.extractfile(item).read()))
        entries = mutate(entries)
        target = self.work / "modified.tar.gz"
        with tarfile.open(target, "w:gz") as archive:
            for name, data in entries:
                item = tarfile.TarInfo(name)
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
        return target

    def reject(self, archive):
        with self.assertRaises((ValueError, KeyError)):
            install.install(archive, self.prefix, self.bin)
        self.assertFalse(self.bin.exists())
        self.assertFalse(self.prefix.exists())

    def test_reproducible_complete_archive(self):
        other = build(ROOT, self.work / "other")
        self.assertEqual(self.archive.read_bytes(), other.read_bytes())
        self.assertTrue(install.REQUIRED <= self.files.keys())
        self.assertEqual(hashlib.sha256(self.archive.read_bytes()).hexdigest(),
                         self.archive.with_name(self.archive.name + ".sha256")
                         .read_text().split()[0])

    def test_installed_launcher_runs_without_source_directory(self):
        launcher = install.install(self.archive, self.prefix, self.bin)
        result = subprocess.run([sys.executable, str(launcher), "--help"],
                                cwd=self.work, capture_output=True, text=True,
                                timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install", result.stdout)
        self.assertEqual(install.verified_release(self.prefix / "releases" / self.version),
                         self.manifest)
        self.assertEqual(install.install(self.archive, self.prefix, self.bin), launcher)

    def test_modified_installed_release_preserves_launcher(self):
        launcher = install.install(self.archive, self.prefix, self.bin)
        old = launcher.read_bytes()
        (self.prefix / "releases" / self.version / "runtime.py").write_text("changed")
        with self.assertRaises(ValueError):
            install.install(self.archive, self.prefix, self.bin)
        with self.assertRaises(ValueError):
            install.activate(self.prefix / "releases" / self.version, self.bin)
        self.assertEqual(launcher.read_bytes(), old)

    def test_duplicate_entry(self):
        self.reject(self.rewritten(lambda entries: entries + [entries[0]]))

    def test_multiple_roots(self):
        self.reject(self.rewritten(lambda entries: [("other/" + entries[0][0].split("/", 1)[1],
                                                     entries[0][1])] + entries[1:]))

    def test_noncanonical_paths(self):
        for path in ("root/../outside.py", "root/./runtime.py", "root//runtime.py",
                     "/root/runtime.py", "root/C:runtime.py", "root\\runtime.py"):
            with self.subTest(path=path):
                self.reject(self.rewritten(lambda entries: [(path, b"bad")] + entries))

    def test_missing_module(self):
        self.reject(self.rewritten(lambda entries: [item for item in entries
                                                    if not item[0].endswith("/runtime.py")]))

    def test_hash_mismatch(self):
        self.reject(self.rewritten(lambda entries: [(name, b"changed" if name.endswith("/runtime.py")
                                                     else data) for name, data in entries]))

    def test_wrong_root_version(self):
        self.reject(self.rewritten(lambda entries: [("w4ve-9.9.9/" + name.split("/", 1)[1], data)
                                                    for name, data in entries]))

    def test_symlink_archive_entry(self):
        target = self.work / "symlink.tar.gz"
        with tarfile.open(target, "w:gz") as archive:
            item = tarfile.TarInfo("w4ve-" + self.version + "/runtime.py")
            item.type = tarfile.SYMTYPE
            item.linkname = "../../outside"
            archive.addfile(item)
        self.reject(target)

    def test_installed_symlink_refused(self):
        install.install(self.archive, self.prefix, self.bin)
        release = self.prefix / "releases" / self.version
        original = release / "runtime.py"
        data = original.read_bytes()
        outside = self.work / "runtime-copy.py"
        outside.write_bytes(data)
        original.unlink()
        try:
            original.symlink_to(outside)
        except OSError as exc:
            self.skipTest("host cannot create symlinks: %s" % exc)
        with self.assertRaises(ValueError):
            install.activate(release, self.bin)

    def test_manifest_paths_and_types(self):
        for value in ([], {"schema": True}, {"schema": 1, "version": 3, "files": {}},
                      {**self.manifest, "files": {**self.manifest["files"], "../outside": "0" * 64}},
                      {**self.manifest, "files": {**self.manifest["files"], "sdk": "0" * 64}}):
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError):
                    install.validate_manifest(value)

    def test_rollback_checks_version_and_paths(self):
        install.install(self.archive, self.prefix, self.bin)
        release = self.prefix / "releases" / self.version
        with self.assertRaises(ValueError):
            install.verified_release(release, "9.9.9")
        manifest = {**self.manifest, "files": {**self.manifest["files"], "../outside": "0" * 64}}
        (release / "distribution.json").write_text(json.dumps(manifest))
        with self.assertRaises(ValueError):
            install.activate(release, self.bin)


if __name__ == "__main__":
    unittest.main()
