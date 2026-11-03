"""Linking a Minecraft account to a Discord account, by a code typed across.

The rule this protects: two accounts belong to one person only when that
person proves both, inside ten minutes, with nobody's help. Proven means a
session from the paired server they are connected to on one side, and the
service holding the community's bot on the other. A name somebody typed is
never one of the halves, a code works once, guessing is capped, and a link
on one community says nothing about another.
"""
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from identity import Authority, IdentityDenied, IdentityThrottled, link_code  # noqa: E402
from test_identity import proof  # noqa: E402

ALICE = "466a0fbd7b87431cab58c1887f577deb"
BOB = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 1000
        self.authority = Authority(Path(self.temp.name) / "private" / "authority.sqlite3",
                                   clock=lambda: self.now)
        self.secret = self.authority.register_instance("alpha", "smp")["secret"]

    def session(self, player=ALICE, name="Alice", **changes):
        return self.authority.create_session(
            proof(self.secret, uuid=player, name=name, issued=self.now, expires=self.now + 100,
                  **changes), "wavechat")["token"]

    def game_code(self, player=ALICE, name="Alice"):
        return self.authority.link_code_for_player(self.session(player, name), "wavechat")["code"]

    # -------------------------------------------------------------- the two ways

    def test_kicked_player_can_redeem_the_code_after_the_game_session_expires(self):
        self.authority.SESSION_LIFETIME = 60
        session = self.session()
        code = self.authority.link_code_for_player(session, 'wavechat')['code']
        self.now += 101
        with self.assertRaises(IdentityDenied):
            self.authority.link_status_player(session, 'wavechat')
        self.authority.link_confirm_discord('alpha', code, '123', 'alice_dc')
        self.assertTrue(self.authority.link_status_player(self.session(), 'wavechat')['linked'])

    def test_a_code_from_the_game_typed_in_discord_links_both(self):
        code = self.game_code()
        self.assertRegex(code, r"^[2-9A-Z]{3}-[2-9A-Z]{3}$")
        link = self.authority.link_confirm_discord("alpha", code, "123456789012345678", "alice_dc")
        self.assertEqual(link["subject"], "minecraft:" + ALICE)
        self.assertEqual(link["minecraft_name"], "Alice")
        status = self.authority.link_status_player(self.session(), "wavechat")
        self.assertTrue(status["linked"])
        self.assertEqual(status["discord_id"], "123456789012345678")

    def test_unlinking_cancels_codes_still_in_flight(self):
        # Found by review: a code asked for before /unlink could tie the
        # accounts again afterwards, from either side.
        first = self.game_code()
        self.authority.link_confirm_discord("alpha", first, "123", "alice_dc")
        pending_game = self.game_code()
        pending_discord = self.authority.link_code_for_discord("alpha", "123", "alice_dc")["code"]
        self.authority.unlink_player(self.session(), "wavechat")
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_discord("alpha", pending_game, "999", "someone_else")
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_player(self.session(), "wavechat", pending_discord)

    def test_unlinking_from_discord_cancels_the_game_side_too(self):
        self.authority.link_confirm_discord("alpha", self.game_code(), "123", "alice_dc")
        pending_game = self.game_code()
        self.authority.unlink_discord("alpha", "123")
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_discord("alpha", pending_game, "123", "alice_dc")

    def test_a_code_from_discord_typed_in_the_game_links_both(self):
        code = self.authority.link_code_for_discord("alpha", "123", "alice_dc")["code"]
        link = self.authority.link_confirm_player(self.session(), "wavechat", code)
        self.assertEqual(link["discord_id"], "123")
        self.assertTrue(self.authority.link_status_discord("alpha", "123")["linked"])

    def test_how_somebody_types_the_code_does_not_matter(self):
        code = self.game_code()
        typed = code.replace("-", " ").lower()
        self.authority.link_confirm_discord("alpha", typed, "1", "x")
        self.assertTrue(self.authority.link_status_discord("alpha", "1")["linked"])

    def test_a_code_never_has_letters_people_confuse(self):
        for _ in range(50):
            raw = link_code(self.game_code())
            self.assertFalse(set(raw) & set("01OIL"))

    # ------------------------------------------------------- what a code is worth

    def test_a_code_works_once(self):
        code = self.game_code()
        self.authority.link_confirm_discord("alpha", code, "1", "x")
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_discord("alpha", code, "2", "y")

    def test_a_code_dies_after_ten_minutes(self):
        code = self.game_code()
        self.now += 601
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_discord("alpha", code, "1", "x")

    def test_asking_again_makes_the_old_code_worthless(self):
        first = self.game_code()
        second = self.game_code()
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_discord("alpha", first, "1", "x")
        self.authority.link_confirm_discord("alpha", second, "1", "x")

    def test_a_game_code_cannot_be_typed_back_into_the_game(self):
        # Each side only accepts the other side's codes, so nobody links an
        # account to itself, or to somebody else's game account.
        code = self.game_code(BOB, "Bob")
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_player(self.session(), "wavechat", code)

    def test_guessing_is_capped_and_the_count_survives_the_refusal(self):
        for _ in range(Authority.LINK_ATTEMPTS):
            with self.assertRaises(IdentityDenied):
                self.authority.link_confirm_discord("alpha", "AAA-AAA", "99", "guesser")
        real = self.game_code()
        with self.assertRaises(IdentityThrottled):
            self.authority.link_confirm_discord("alpha", real, "99", "guesser")
        self.now += 601
        self.authority.link_confirm_discord("alpha", self.game_code(), "99", "guesser")

    # ----------------------------------------------------------------- one to one

    def test_relinking_replaces_the_old_link_on_either_side(self):
        self.authority.link_confirm_discord("alpha", self.game_code(), "1", "first")
        self.authority.link_confirm_discord("alpha", self.game_code(), "2", "second")
        self.assertFalse(self.authority.link_status_discord("alpha", "1")["linked"])
        self.assertEqual(self.authority.link_status_player(self.session(), "wavechat")["discord_id"], "2")
        self.authority.link_confirm_discord("alpha", self.game_code(BOB, "Bob"), "2", "second")
        self.assertFalse(self.authority.link_status_player(self.session(), "wavechat")["linked"])

    def test_a_link_says_which_older_link_it_took_away(self):
        first = self.authority.link_confirm_discord("alpha", self.game_code(), "1", "first")
        self.assertEqual(first["replaced"], [])
        again = self.authority.link_confirm_discord("alpha", self.game_code(), "1", "first")
        self.assertEqual(again["replaced"], [])
        moved = self.authority.link_confirm_discord("alpha", self.game_code(), "2", "second")
        self.assertEqual([(r["discord_id"], r["minecraft_name"]) for r in moved["replaced"]], [("1", "Alice")])
        both = self.authority.link_confirm_discord("alpha", self.game_code(BOB, "Bob"), "3", "third")
        self.assertEqual(both["replaced"], [])
        crossed = self.authority.link_confirm_discord("alpha", self.game_code(BOB, "Bob"), "2", "second")
        self.assertEqual(sorted(r["discord_id"] for r in crossed["replaced"]), ["2", "3"])

    def test_unlinking_works_from_both_sides(self):
        self.authority.link_confirm_discord("alpha", self.game_code(), "1", "x")
        self.assertTrue(self.authority.unlink_player(self.session(), "wavechat")["removed"])
        self.assertFalse(self.authority.unlink_player(self.session(), "wavechat")["removed"])
        self.authority.link_confirm_discord("alpha", self.game_code(), "1", "x")
        self.assertTrue(self.authority.unlink_discord("alpha", "1")["removed"])
        self.assertFalse(self.authority.link_status_discord("alpha", "1")["linked"])

    def test_a_link_changes_the_policy_revision(self):
        before = self.authority.links("alpha")["policy_revision"]
        self.authority.link_confirm_discord("alpha", self.game_code(), "1", "x")
        self.assertNotEqual(self.authority.links("alpha")["policy_revision"], before)

    def test_a_blocked_account_cannot_be_linked(self):
        code = self.game_code()
        self.authority.set_blocked("alpha", "minecraft:" + ALICE, True)
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_discord("alpha", code, "1", "x")

    # ------------------------------------------------------------ communities

    def test_a_link_belongs_to_one_community(self):
        other = self.authority.register_instance("beta", "lobby")["secret"]
        self.authority.link_confirm_discord("alpha", self.game_code(), "1", "x")
        self.assertFalse(self.authority.link_status_discord("beta", "1")["linked"])
        beta = self.authority.create_session(
            proof(other, community="beta", instance="lobby", issued=self.now,
                  expires=self.now + 100), "wavechat")["token"]
        code = self.authority.link_code_for_player(beta, "wavechat")["code"]
        with self.assertRaises(IdentityDenied):
            self.authority.link_confirm_discord("alpha", code, "1", "x")

    def test_an_unknown_community_is_refused(self):
        with self.assertRaises(IdentityDenied):
            self.authority.link_code_for_discord("nobody", "1", "x")

    def test_lookup_answers_both_ways_and_is_bounded(self):
        self.authority.link_confirm_discord("alpha", self.game_code(), "1", "alice_dc")
        self.authority.link_confirm_discord("alpha", self.game_code(BOB, "Bob"), "2", "bob_dc")
        by_subject = self.authority.links("alpha", subjects=["minecraft:" + ALICE])["links"]
        self.assertEqual([row["discord_id"] for row in by_subject], ["1"])
        both = self.authority.links("alpha", subjects=["minecraft:" + ALICE], discord_ids=["1", "2"])["links"]
        self.assertEqual(sorted(row["minecraft_name"] for row in both), ["Alice", "Bob"])
        with self.assertRaises(ValueError):
            self.authority.links("alpha", discord_ids=["1"] * 501)

    def test_names_are_checked(self):
        with self.assertRaises(ValueError):
            self.authority.link_code_for_discord("alpha", "not-a-number", "x")
        with self.assertRaises(ValueError):
            self.authority.link_code_for_discord("alpha", "1", "")
        with self.assertRaises(ValueError):
            self.authority.link_code_for_discord("alpha", "1", "bad\nname")


if __name__ == "__main__":
    unittest.main()
