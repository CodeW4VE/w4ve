"""Discord answers chosen by name, never typed as IDs.

What is checked: a bot in one Discord server never asks which server, a bot
in several says so in words, and the invite link carries the scope that lets
the bot publish /link and /unlink.
"""
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import discover  # noqa: E402


class WhichDiscordServer(unittest.TestCase):

    def test_one_server_is_used_without_asking(self):
        with mock.patch.object(discover, "discord_guilds", return_value=[("42", "Mine")]), \
                mock.patch.object(discover, "discord_channels",
                                  return_value=[("7", "General / #chat")]) as channels:
            options = discover.options_for("discord.channel", "token")
        channels.assert_called_once_with("token", "42")
        self.assertEqual(options, [("7", "General / #chat")])

    def test_several_servers_ask_for_one_in_words(self):
        with mock.patch.object(discover, "discord_guilds", return_value=[("1", "A"), ("2", "B")]):
            with self.assertRaises(discover.DiscoveryError) as told:
                discover.options_for("discord.role", "token")
        self.assertIn("2 Discord servers", str(told.exception))

    def test_a_chosen_server_wins(self):
        with mock.patch.object(discover, "discord_guilds") as guilds, \
                mock.patch.object(discover, "discord_roles", return_value=[("5", "@Mods")]) as roles:
            discover.options_for("discord.role", "token", {"discord_guild": "99"})
        guilds.assert_not_called()
        roles.assert_called_once_with("token", "99")


class Invite(unittest.TestCase):

    def test_the_invite_lets_the_bot_publish_slash_commands(self):
        url = discover.invite_url("123")
        self.assertIn("scope=bot%20applications.commands", url)
        self.assertIn("client_id=123", url)


class RateLimit(unittest.TestCase):
    """4-nov, real test: a 429 right after the token check sent the admin away."""

    def busy(self, retry_after="0.01"):
        import email.message
        import io
        import urllib.error
        headers = email.message.Message()
        headers["Retry-After"] = retry_after
        return urllib.error.HTTPError(discover.API + "/x", 429, "Too Many Requests", headers, io.BytesIO(b"{}"))

    def test_a_429_is_waited_out_and_retried(self):
        answers = [self.busy(), self.busy(), [{"id": "1", "name": "Desamparados"}]]

        def once(path, token):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(discover, "_get_once", side_effect=once), \
                mock.patch("time.sleep") as slept:
            self.assertEqual(discover.discord_guilds("t"), [("1", "Desamparados")])
        self.assertEqual(slept.call_count, 2)

    def test_a_429_that_never_ends_says_so(self):
        with mock.patch.object(discover, "_get_once", side_effect=lambda p, t: (_ for _ in ()).throw(self.busy())), \
                mock.patch("time.sleep"):
            with self.assertRaises(discover.DiscoveryError) as caught:
                discover.discord_guilds("t")
        self.assertIn("slow down", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
