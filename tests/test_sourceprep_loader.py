"""sourceprep.loader_version with the Fabric server launcher that `w4ve init --create` downloads.

That launcher does not list the loader in its manifest: it fetches the loader on first start.
Found in the 3-nov-2026 test as an admin: `w4ve source prepare --chat` refused a server that
W4VE itself had made. The libraries folder is the evidence, if exactly one loader is there.
"""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import sourceprep  # noqa: E402


def loader_jar(game, version):
    path = game / f"libraries/net/fabricmc/fabric-loader/{version}/fabric-loader-{version}.jar"
    path.parent.mkdir(parents=True)
    with zipfile.ZipFile(path, "w") as jar:
        jar.writestr("net/fabricmc/loader/impl/launch/server/FabricServerLauncher.class", b"")


def new_launcher(game):
    with zipfile.ZipFile(game / "fabric-server-launch.jar", "w") as jar:
        jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nMain-Class: net.fabricmc.installer.ServerLauncher\n")


class LoaderVersionTest(unittest.TestCase):
    def test_new_launcher_reads_the_libraries_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            game = Path(folder)
            new_launcher(game)
            loader_jar(game, "0.20.1")
            self.assertEqual(sourceprep.loader_version(game, "java -jar fabric-server-launch.jar nogui"), "0.20.1")

    def test_before_first_start_it_says_what_to_do(self):
        with tempfile.TemporaryDirectory() as folder:
            game = Path(folder)
            new_launcher(game)
            with self.assertRaisesRegex(ValueError, "w4ve run"):
                sourceprep.loader_version(game, "java -jar fabric-server-launch.jar nogui")

    def test_two_loaders_is_not_a_guess(self):
        with tempfile.TemporaryDirectory() as folder:
            game = Path(folder)
            new_launcher(game)
            loader_jar(game, "0.19.5")
            loader_jar(game, "0.20.1")
            with self.assertRaises(ValueError):
                sourceprep.loader_version(game, "java -jar fabric-server-launch.jar nogui")


if __name__ == "__main__":
    unittest.main()
