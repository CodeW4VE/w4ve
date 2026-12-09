"""`server._mcdr_server.permission_manager`: MCDR's private core, which plugins use to list a permission level.

Found under wings on 8-dic-2026 with a copy of MineWave's plugins server: `mw_perm_sync` raised
`AttributeError: 'PluginServerInterface' object has no attribute '_mcdr_server'` on every pass, so it promoted
Monkeys to helper but never demoted anyone who left the role.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcdr.interface import PluginServerInterface  # noqa: E402
from mcdr.permission import HELPER, PermissionFile, level_from  # noqa: E402


class Host:
    """The three things the view needs from the real host, with the real permission file underneath."""

    def __init__(self, path):
        self.permissions = PermissionFile(path)

    def permission_of(self, obj):
        return self.permissions.level_of(obj)

    def set_permission(self, player, level):
        level = level_from(level)
        self.permissions.set_level(player, level)
        return level

    def reload_permissions(self):
        self.permissions.load()
        return True


class McdrServerInternals(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "permission.yml"
        self.path.write_text("default_level: user\nowner:\n- TVTvirus\nadmin:\n- Manke\n"
                             "helper:\n- Hugo\n- Exmonkey\nuser:\n- Alguien\n")
        self.server = PluginServerInterface(Host(self.path), plugin=None)

    def test_what_mw_perm_sync_does(self):
        members = {"Hugo", "Nuevo"}
        pm = self.server.get_permission_level
        for name in sorted(members):
            if pm(name) < HELPER:
                self.server.set_permission_level(name, HELPER)
        helpers = list(self.server._mcdr_server.permission_manager.get_permission_group_list(HELPER))
        self.assertEqual(sorted(helpers), ["Exmonkey", "Hugo", "Nuevo"])
        for name in helpers:
            if name not in members and pm(name) == HELPER:
                self.server.set_permission_level(name, 1)
        text = self.path.read_text()
        self.assertIn("- Nuevo", text)
        self.assertEqual(self.server.get_permission_level("Exmonkey"), 1)
        self.assertEqual(self.server.get_permission_level("Hugo"), HELPER)
        self.assertEqual(self.server.get_permission_level("Manke"), 3, "admins are never touched")

    def test_levels_by_name_or_number_like_mcdr(self):
        pmgr = self.server._mcdr_server.permission_manager
        self.assertEqual(pmgr.get_permission_group_list("admin"), ["Manke"])
        self.assertEqual(pmgr.get_permission_group_list(4), ["TVTvirus"])
        self.assertEqual(pmgr.get_player_permission_level("Alguien"), 1)
        self.assertEqual(pmgr.get_default_permission_level(), 1)

    def test_the_rest_of_mcdr_core_is_not_pretended(self):
        with self.assertRaises(AttributeError):
            self.server._mcdr_server.plugin_manager
        self.assertIs(self.server._mcdr_server, self.server._mcdr_server)


if __name__ == "__main__":
    unittest.main()
