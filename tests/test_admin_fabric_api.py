import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sourceprep
import w4ve


class FabricDependencyTests(unittest.TestCase):
    def test_malformed_version_service_is_a_clear_refusal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nmc="1.21.1"\nkind="server"\n')
            with mock.patch.object(w4ve, 'fetch', return_value='{"error":"unavailable"}'):
                with self.assertRaisesRegex(ValueError, 'invalid version list'):
                    sourceprep.ensure_fabric_api(w4ve.Server(root))
            self.assertFalse((root / 'mods').exists())

    def test_download_is_filtered_verified_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nmc="1.21.1"\nkind="server"\n')
            server = w4ve.Server(root)
            def download(url, destination, hashes, **kwargs):
                self.assertIn('sha512', hashes)
                with zipfile.ZipFile(destination, 'w') as jar:
                    jar.writestr('fabric.mod.json', json.dumps({'id': 'fabric-api', 'version': '1.0', 'environment': '*', 'depends': {'minecraft': '1.21.1'}}))
                return destination, None
            # First what Modrinth answered on 3-nov: a newer release with no game versions.
            versions = [{'version_type': 'release', 'game_versions': [], 'files': [{'primary': True, 'url': 'https://cdn.modrinth.com/wrong.jar', 'hashes': {'sha512': 'cd' * 64}}]},
                        {'version_type': 'release', 'game_versions': ['1.21.1'], 'files': [{'primary': True, 'url': 'https://cdn.modrinth.com/fixture.jar', 'hashes': {'sha512': 'ab' * 64}}]}]
            with mock.patch.object(w4ve, 'fetch', return_value=json.dumps(versions)) as fetch, \
                    mock.patch.object(w4ve, 'download', side_effect=download) as download_mock, \
                    contextlib.redirect_stdout(io.StringIO()):
                first = sourceprep.ensure_fabric_api(server)
                self.assertEqual(sourceprep.ensure_fabric_api(server), first)
            download_mock.assert_called_once()
            self.assertEqual(download_mock.call_args.args[0], 'https://cdn.modrinth.com/fixture.jar')
            self.assertIn('1.21.1', fetch.call_args.args[0])
            self.assertEqual(len(list((root / 'mods').glob('*.jar'))), 1)
            # Written down as W4VE's, so doctor does not call it a stranger (21-dic).
            again = w4ve.Server(root)
            entry = again.state['pieces']['fabric-api']
            self.assertEqual((entry['source'], entry['version'], entry['file']), ('dependency', '1.0', first.name))
            self.assertEqual(again.pins.get('fabric-api'), '1.0')

    def test_a_jar_that_was_already_there_stays_the_owners(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nmc="1.21.1"\nkind="server"\n')
            (root / 'mods').mkdir()
            with zipfile.ZipFile(root / 'mods/fabric-api-mine.jar', 'w') as jar:
                jar.writestr('fabric.mod.json', json.dumps({'id': 'fabric-api', 'version': '9', 'environment': '*', 'depends': {'minecraft': '1.21.1'}}))
            with contextlib.redirect_stdout(io.StringIO()):
                sourceprep.ensure_fabric_api(w4ve.Server(root))
            self.assertNotIn('fabric-api', w4ve.Server(root).state.get('pieces', {}))

    def test_an_unfiltered_list_falls_back_to_the_version_name(self):
        """3-nov-2026: Modrinth ignored the filter and every game_versions was empty."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nmc="1.21.1"\nkind="server"\n')
            def entry(number):
                return {'version_type': 'release', 'game_versions': [], 'version_number': number,
                        'files': [{'primary': True, 'url': f'https://cdn.modrinth.com/{number}.jar', 'hashes': {'sha512': 'ab' * 64}}]}
            versions = [entry('0.165.2+26.3'), entry('0.141.6+1.21.11'), entry('0.116.17+1.21.1')]
            def download(url, destination, hashes, **kwargs):
                with zipfile.ZipFile(destination, 'w') as jar:
                    jar.writestr('fabric.mod.json', json.dumps({'id': 'fabric-api', 'version': '0.116.17+1.21.1', 'environment': '*', 'depends': {'minecraft': '~1.21.1'}}))
                return destination, None
            with mock.patch.object(w4ve, 'fetch', return_value=json.dumps(versions)), \
                    mock.patch.object(w4ve, 'download', side_effect=download) as download_mock, \
                    contextlib.redirect_stdout(io.StringIO()):
                sourceprep.ensure_fabric_api(w4ve.Server(root))
            self.assertEqual(download_mock.call_args.args[0], 'https://cdn.modrinth.com/0.116.17+1.21.1.jar')

    def test_existing_incompatible_dependency_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'w4ve.toml').write_text('[server]\nmc="1.21.1"\nkind="server"\n')
            (root / 'mods').mkdir()
            existing = root / 'mods/old.jar'
            with zipfile.ZipFile(existing, 'w') as jar:
                jar.writestr('fabric.mod.json', json.dumps({'id': 'fabric-api', 'version': 'old', 'environment': '*', 'depends': {'minecraft': '1.20'}}))
            original = existing.read_bytes()
            with self.assertRaises(ValueError):
                sourceprep.ensure_fabric_api(w4ve.Server(root))
            self.assertEqual(existing.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
