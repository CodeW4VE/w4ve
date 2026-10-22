"""Adding a second server to a community with a code, never an ID.

The rule this protects: a server joins a community only by spending a code
the operator of a paired server asked for, inside thirty minutes, once. What
it gets is its own issuer secret and its own name, so players on it are the
same players everywhere else in the community and `/chat cmp off` means
something. Guessing codes is capped for everybody at once, because a joining
server has no identity yet to count its tries against.
"""
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from identity import Authority, IdentityConflict, IdentityDenied, IdentityThrottled  # noqa: E402
from pairing import default_server_name  # noqa: E402
from test_identity import proof  # noqa: E402

ALICE = "466a0fbd7b87431cab58c1887f577deb"
RESOURCES = [{"id": "global", "name": "Global chat", "operations": ["read", "send"]}]


class CommunityServers(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 1000
        self.authority = Authority(Path(self.temp.name) / "private" / "authority.sqlite3",
                                   clock=lambda: self.now)
        self.first = self.authority.provision_binding("chat", "wavechat", RESOURCES)
        self.authority.name_instance(self.first["community"], self.first["instance"], "smp")

    def names(self):
        return [row["name"] for row in self.authority.community_servers(self.first["community"])["servers"]]

    # ---------------------------------------------------------------- joining

    def test_a_code_adds_a_named_server_to_the_same_community(self):
        invite = self.authority.invite_server("chat", "cmp")
        self.assertRegex(invite["code"], r"^W4-[2-9A-Z]{4}-[2-9A-Z]{4}$")
        joined = self.authority.join_server(invite["code"])
        self.assertEqual(joined["community"], self.first["community"])
        self.assertNotEqual(joined["instance"], self.first["instance"])
        self.assertEqual(joined["name"], "cmp")
        self.assertEqual(joined["resources"], self.first["resources"])
        self.assertEqual(self.names(), ["cmp", "smp"])

    def test_the_joined_server_vouches_for_its_own_players(self):
        joined = self.authority.join_server(self.authority.invite_server("chat", "cmp")["code"])
        session = self.authority.create_session(
            proof(joined["secret"], community=joined["community"], instance=joined["instance"],
                  uuid=ALICE, name="Alice", issued=self.now, expires=self.now + 100), "wavechat")
        self.assertTrue(session["token"])

    def test_a_code_is_typed_loosely_and_works_once(self):
        code = self.authority.invite_server("chat", "cmp")["code"]
        self.authority.join_server("  " + code.lower() + " ")
        with self.assertRaises(IdentityDenied):
            self.authority.join_server(code)

    def test_a_code_expires(self):
        code = self.authority.invite_server("chat", "cmp")["code"]
        self.now += Authority.INVITE_LIFETIME
        with self.assertRaises(IdentityDenied):
            self.authority.join_server(code)

    def test_guessing_is_capped_for_everybody(self):
        code = self.authority.invite_server("chat", "cmp")["code"]
        for _ in range(Authority.INVITE_ATTEMPTS):
            with self.assertRaises(IdentityDenied):
                self.authority.join_server("W4-AAAA-AAAA")
        with self.assertRaises(IdentityThrottled):
            self.authority.join_server(code)
        self.now += 601
        self.assertEqual(self.authority.join_server(code)["name"], "cmp")

    def test_only_a_paired_service_can_invite(self):
        with self.assertRaises(IdentityDenied):
            self.authority.invite_server("nobody", "cmp")

    # ------------------------------------------------------------------ names

    def test_two_servers_never_share_a_name(self):
        with self.assertRaises(IdentityConflict):
            self.authority.invite_server("chat", "smp")
        first = self.authority.invite_server("chat", "cmp")["code"]
        second = self.authority.invite_server("chat", "cmp")["code"]
        self.authority.join_server(first)
        with self.assertRaises(IdentityConflict):
            self.authority.join_server(second)
        self.assertEqual(self.names(), ["cmp", "smp"])

    def test_a_server_can_be_renamed_into_a_free_name(self):
        self.authority.name_instance(self.first["community"], self.first["instance"], "survival")
        self.assertEqual(self.names(), ["survival"])

    def test_names_are_something_a_player_can_type(self):
        for bad in ("", "SMP", "smp server", "-smp", "a" * 25):
            with self.assertRaises(ValueError):
                self.authority.invite_server("chat", bad)

    # ----------------------------------------------------------------- styles

    def styles(self):
        return {row["name"]: (row["color"], row["label"])
                for row in self.authority.community_servers(self.first["community"])["servers"]}

    def test_servers_get_minewave_colours_in_the_order_they_joined(self):
        for name in ("cmp", "cmp2", "mirror"):
            self.authority.join_server(self.authority.invite_server("chat", name)["code"])
        self.assertEqual(self.styles(), {"smp": ("aqua", "smp"), "cmp": ("light_purple", "cmp"),
                                         "cmp2": ("red", "cmp2"), "mirror": ("yellow", "mirror")})

    def test_a_chosen_colour_is_kept_and_not_handed_out_again(self):
        joined = self.authority.join_server(self.authority.invite_server("chat", "cmp")["code"])
        self.authority.style_instance(self.first["community"], joined["instance"], color="aqua", label="c")
        styles = self.styles()
        self.assertEqual(styles["cmp"], ("aqua", "c"))
        self.assertNotEqual(styles["smp"][0], "aqua")

    def test_changing_the_label_keeps_the_colour(self):
        self.authority.style_instance(self.first["community"], self.first["instance"], color="gold")
        self.authority.style_instance(self.first["community"], self.first["instance"], label="S")
        self.assertEqual(self.styles()["smp"], ("gold", "S"))

    def test_colours_and_labels_are_checked(self):
        for color, label in (("pink", None), (None, ""), (None, "a label that is long")):
            with self.assertRaises(ValueError):
                self.authority.style_instance(self.first["community"], self.first["instance"], color, label)

    def test_a_folder_becomes_a_name(self):
        self.assertEqual(default_server_name("/srv/My SMP"), "my-smp")
        self.assertEqual(default_server_name("/srv/__"), "server")
        self.assertEqual(default_server_name("C:/servers/cmp"), "cmp")


if __name__ == "__main__":
    unittest.main()
