"""A server telling its community's hub who is on it, and asking for the board.

The proof is checked by the real W4VE authority (the one the hub asks), so a
Python proof that the hub would refuse fails here. The hub itself is a fake
that keeps the contract of WaveChat-Server's /v2/community routes; the real
routes are tested against a real authority in WaveChat-Server
(tools/test_community_board.py) and end to end in tools/check_joinboard.py.
"""
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import community  # noqa: E402
from community import CommunityLink, CommunityError, instance_proof, read_identity  # noqa: E402
from identity import Authority  # noqa: E402
from mcdr.info import PlayerTracker  # noqa: E402

RESOURCES = [{"id": "channel:global", "name": "Global", "operations": ["read", "send"]}]


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeHub:
    """WaveChat-Server's contract: session for a good proof, presence, board."""

    def __init__(self, authority):
        self.authority = authority
        self.sessions = set()
        self.reports = []
        self.board_reads = 0
        self.down = False

    def __call__(self, request, timeout=None):
        if self.down:
            raise urllib.error.URLError("connection refused")
        path = request.full_url.split("://", 1)[1].split("/", 1)[1]
        body = json.loads(request.data) if request.data else None
        token = (request.headers.get("Authorization") or "")[len("Bearer "):]
        if path == "v2/chat/transport/session":
            try:
                session = self.authority.create_instance_session(body["proof"], "wavechat")
            except Exception:
                raise urllib.error.HTTPError(request.full_url, 401, "refused", {}, None)
            self.sessions.add(session["token"])
            return Reply(json.dumps(session).encode())
        if token not in self.sessions:
            raise urllib.error.HTTPError(request.full_url, 401, "no session", {}, None)
        if path == "v2/community/presence":
            self.reports.append(body["players"])
            return Reply(b'{"ok": true}')
        if path == "v2/community/board":
            self.board_reads += 1
            return Reply(json.dumps({"you": "i_smp", "servers": [
                {"instance": "i_smp", "name": "smp", "color": "aqua", "label": "smp",
                 "players": self.reports[-1] if self.reports else None}]}).encode())
        raise urllib.error.HTTPError(request.full_url, 404, "nope", {}, None)


class Link(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.authority = Authority(self.root / "authority.sqlite3")
        self.paired = self.authority.provision_binding("wavechat-server", "wavechat", RESOURCES)
        self.identity = {"schema": 1, "owner": "wavechat-server", "audience": "wavechat",
                         "community": self.paired["community"], "instance": self.paired["instance"],
                         "secret": self.paired["secret"], "public_url": "https://hub.example"}
        self.hub = FakeHub(self.authority)
        self.now = [1000.0]
        self.tracker = PlayerTracker()
        self.online = [True]
        self.logged = []
        self.link = CommunityLink(self.identity, lambda: self.tracker.players() if self.online[0] else None,
                                  log=self.logged.append, clock=lambda: self.now[0], opener=self.hub)

    def join(self, name, bot=False):
        self.tracker.online[name] = {"name": name, "uuid": "", "bot": bot}

    def test_a_python_proof_is_one_the_real_authority_accepts(self):
        proof = instance_proof(self.identity["secret"], self.identity["community"], self.identity["instance"])
        session = self.authority.create_instance_session(proof, "wavechat")
        self.assertEqual(self.authority.inspect_instance(session["token"], "wavechat")["instance"],
                         self.identity["instance"])
        wrong = instance_proof("x" * 64, self.identity["community"], self.identity["instance"])
        with self.assertRaises(Exception):
            self.authority.create_instance_session(wrong, "wavechat")

    def test_the_list_goes_out_on_a_change_and_on_the_heartbeat_only(self):
        self.join("TVTvirus")
        self.join("bot_digsort", bot=True)
        self.assertTrue(self.link.publish())
        self.assertEqual(self.hub.reports[-1], [{"uuid": "", "name": "bot_digsort", "bot": True},
                                                {"uuid": "", "name": "TVTvirus", "bot": False}])
        self.assertFalse(self.link.publish())                   # nothing changed
        self.now[0] += community.BEAT + 1
        self.assertTrue(self.link.publish())                    # heartbeat
        self.tracker.online.pop("TVTvirus")
        self.assertTrue(self.link.publish())                    # somebody left
        self.assertEqual([p["name"] for p in self.hub.reports[-1]], ["bot_digsort"])
        self.assertEqual(len(self.hub.sessions), 1)             # one session for all of it

    def test_nothing_is_said_while_the_server_is_not_running(self):
        self.online[0] = False
        self.assertFalse(self.link.publish(force=True))
        self.assertEqual(self.hub.reports, [])

    def test_a_hub_that_forgot_the_session_gets_a_new_proof_once(self):
        self.join("TVTvirus")
        self.link.publish()
        self.hub.sessions.clear()                               # the hub restarted
        self.join("Steve")
        self.assertTrue(self.link.publish())
        self.assertEqual(len(self.hub.sessions), 1)

    def test_the_session_is_renewed_before_it_runs_out(self):
        self.link.publish(force=True)
        self.now[0] += 290                                      # five minute sessions
        self.link.publish(force=True)
        self.assertEqual(len(self.hub.sessions), 2)

    def test_the_board_is_cached_for_a_few_seconds_and_our_report_refreshes_it(self):
        self.join("TVTvirus")
        self.link.publish()
        board = self.link.board()
        self.assertEqual(board["you"], "i_smp")
        self.assertEqual(board["servers"][0]["players"][0]["name"], "TVTvirus")
        self.link.board()
        self.assertEqual(self.hub.board_reads, 1)
        self.now[0] += community.BOARD_CACHE + 1
        self.link.board()
        self.assertEqual(self.hub.board_reads, 2)
        self.join("Steve")
        self.link.publish()
        self.link.board()
        self.assertEqual(self.hub.board_reads, 3)

    def test_an_unreachable_hub_is_said_once_and_its_return_too(self):
        self.join("TVTvirus")
        self.hub.down = True
        for _ in range(3):
            self.link.tick()
        self.assertEqual(len(self.logged), 1)
        self.assertIn("cannot tell the hub", self.logged[0])
        self.hub.down = False
        self.link.tick()
        self.assertEqual(self.logged[-1], "community: hub reachable again")
        with self.assertRaises(CommunityError):
            self.hub.down = True
            self.now[0] += community.BOARD_CACHE + 1
            self.link.board()

    def test_only_a_complete_identity_makes_a_link(self):
        path = self.root / "game" / community.IDENTITY_FILE
        self.assertIsNone(CommunityLink.for_game_dir(self.root / "game", list))
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(self.identity))
        self.assertEqual(CommunityLink.for_game_dir(self.root / "game", list).instance, self.identity["instance"])
        for broken in ({**self.identity, "secret": ""}, {**self.identity, "public_url": "ftp://x"},
                       {**self.identity, "schema": 2}, "nope"):
            path.write_text(json.dumps(broken))
            self.assertIsNone(read_identity(path))


class SeededFromList(unittest.TestCase):
    def test_an_adopted_server_starts_from_list_and_guesses_bots_by_name(self):
        tracker = PlayerTracker()
        self.assertTrue(tracker.seed_from_list(
            "There are 3 of a max of 80 players online: Bot_ms, Makena, load_bot"))
        self.assertEqual({p["name"]: p["bot"] for p in tracker.players()},
                         {"Bot_ms": True, "Makena": False, "load_bot": True})
        self.assertFalse(tracker.seed_from_list("There are 0 of a max of 80 players online:"))

    def test_seeding_never_overwrites_what_the_console_said(self):
        tracker = PlayerTracker()
        tracker.online["gmf_nether"] = {"name": "gmf_nether", "uuid": "", "bot": True}
        self.assertFalse(tracker.seed_from_list("There are 1 of a max of 80 players online: Makena"))
        self.assertEqual([p["name"] for p in tracker.players()], ["gmf_nether"])


if __name__ == "__main__":
    unittest.main()
