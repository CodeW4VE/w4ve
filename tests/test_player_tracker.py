"""Who is on the server, read off its console the way MCDR reads it.

The lines are copied from a real MineWave server (the mirror, 9-dic-2026),
because the bug this fixes only exists in real lines: MineWaveCarpet appends
"(spawned by X)" and "(without WaveChat, blame them)" to "joined the game",
and W4VE used to read joins from that line, so those players never joined as
far as plugins could tell. MCDR never had the problem: it reads the login line.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcdr.host import Host  # noqa: E402
from mcdr.info import PlayerTracker, parse_server_line, player_event  # noqa: E402
from worker import named_events  # noqa: E402

P = "[05:33:42] [Server thread/INFO]: "
UUID_LINE = "[05:33:42] [User Authenticator #4/INFO]: UUID of player TVTvirus is 466a0fbd-7b87-431c-ab58-c1887f577deb"
LOGIN = P + "TVTvirus[/203.0.113.7:36734] logged in with entity id 3068 at (513.7, 90.0, -1156.4)"
JOINED = P + "TVTvirus joined the game"
BOT_LOGIN = P + "gmf_nether[local] logged in with entity id 3 at (-2635.7, 89.8, -1291.2)"
BOT_JOINED = P + "gmf_nether joined the game"
SPAWNED_LOGIN = P + "bot_mwtest[local] logged in with entity id 7 at (0.5, 64.0, 0.5)"
SPAWNED_JOINED = P + "bot_mwtest joined the game (spawned by console)"
BLAMED_LOGIN = P + "Alex[/10.0.0.9:5555] logged in with entity id 9 at (0.5, 64.0, 0.5)"
BLAMED_JOINED = P + "Alex joined the game (without WaveChat, blame them)"


def feed(tracker, *lines):
    return [found for found in (tracker.feed(parse_server_line(line)) for line in lines) if found]


class TheTracker(unittest.TestCase):
    def test_a_person_joins_once_with_uuid_and_is_not_a_bot(self):
        tracker = PlayerTracker()
        self.assertEqual(feed(tracker, UUID_LINE, LOGIN, JOINED), [("joined", "TVTvirus")])
        self.assertEqual(tracker.players(), [{"name": "TVTvirus", "uuid": "466a0fbd7b87431cab58c1887f577deb",
                                              "bot": False}])

    def test_a_carpet_bot_logs_in_from_local_whatever_it_is_called(self):
        tracker = PlayerTracker()
        self.assertEqual(feed(tracker, BOT_LOGIN, BOT_JOINED), [("joined", "gmf_nether")])
        self.assertEqual(tracker.players(), [{"name": "gmf_nether", "uuid": "", "bot": True}])

    def test_lines_that_mods_append_to_still_join(self):
        tracker = PlayerTracker()
        self.assertEqual(feed(tracker, SPAWNED_LOGIN, SPAWNED_JOINED, BLAMED_LOGIN, BLAMED_JOINED),
                         [("joined", "bot_mwtest"), ("joined", "Alex")])
        self.assertEqual({p["name"]: p["bot"] for p in tracker.players()}, {"bot_mwtest": True, "Alex": False})

    def test_without_a_login_line_the_join_line_is_the_fallback(self):
        tracker = PlayerTracker()
        self.assertEqual(feed(tracker, BLAMED_JOINED), [("joined", "Alex")])
        self.assertEqual(feed(tracker, BLAMED_JOINED), [])

    def test_leaving_takes_them_off_and_a_restart_empties_it(self):
        tracker = PlayerTracker()
        feed(tracker, LOGIN, BOT_LOGIN)
        self.assertEqual(feed(tracker, P + "TVTvirus left the game"), [("left", "TVTvirus")])
        self.assertEqual([p["name"] for p in tracker.players()], ["gmf_nether"])
        feed(tracker, P + "Starting minecraft server version 1.21")
        self.assertEqual(tracker.players(), [])

    def test_chat_cannot_forge_a_join_or_a_login(self):
        tracker = PlayerTracker()
        self.assertEqual(feed(tracker, P + "<malo> Fulano joined the game",
                              P + "<malo> Fulano[local] logged in with entity id 1 at (0, 0, 0)"), [])
        self.assertEqual(tracker.players(), [])

    def test_the_stateless_reading_also_understands_the_new_lines(self):
        self.assertEqual(player_event(parse_server_line(SPAWNED_JOINED)), ("joined", "bot_mwtest"))
        self.assertEqual(player_event(parse_server_line(LOGIN)), ("joined", "TVTvirus"))


class PluginsHearEveryJoinOnce(unittest.TestCase):
    def test_mcdr_plugins_get_one_on_player_joined_for_each_line_shape(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        host = Host(Path(temp.name), on_output=lambda line: None)
        heard = []
        host.dispatch = lambda event, *args: heard.append((event, args[0] if args else None))
        for line in (UUID_LINE, LOGIN, JOINED, SPAWNED_LOGIN, SPAWNED_JOINED, BLAMED_LOGIN, BLAMED_JOINED):
            host.feed_line(line)
        joins = [who for event, who in heard if event == "on_player_joined"]
        self.assertEqual(joins, ["TVTvirus", "bot_mwtest", "Alex"])

    def test_native_plugins_get_one_player_joined_too(self):
        tracker = PlayerTracker()
        events = [event for line in (LOGIN, JOINED, BLAMED_LOGIN, BLAMED_JOINED)
                  for event in named_events(line, tracker)]
        self.assertEqual([(name, payload["player"]) for name, payload in events if name == "player_joined"],
                         [("player_joined", "TVTvirus"), ("player_joined", "Alex")])


if __name__ == "__main__":
    unittest.main()
