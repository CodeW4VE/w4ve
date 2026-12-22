"""Info: one line off the server console, parsed into something usable.

Every plugin that reacts to what happens in game gets one of these. It carries
the raw line, what the server said, and, when a player said it, who. The
distinction between `is_player` and `is_user` is the one plugins actually
branch on, and Here branches on it twice in nine lines.

Reimplemented from documented behaviour, never copied: MCDR is LGPL-3.0.

The parsing here is the part W4VE intends to outgrow. Reading chat by matching
the shape of a log line is what MCDR has to do, and since Minecraft 26.1 ships
unobfuscated a companion mod can hand over typed events instead. Until that
exists (RFC-0003), this is how a plugin hears anything, so it has to be right.
"""

import re

# `[13:24:11] [Server thread/INFO]: <TVTvirus> hello`
VANILLA = re.compile(
    r"^\[(?P<hour>\d+):(?P<min>\d+):(?P<sec>\d+)\] "
    r"\[(?P<thread>[^/]+)/(?P<level>[A-Z]+)\][^:]*: (?P<content>.*)$")

# Paper folds the thread into the prefix: `[13:24:11 INFO]: something`
BUKKIT = re.compile(
    r"^\[(?P<hour>\d+):(?P<min>\d+):(?P<sec>\d+) (?P<level>[A-Z]+)\]: "
    r"(?P<content>.*)$")

# Terminal colour codes. Paper writes them around a player's display name, so a
# join reaches the console as `\x1b[91mTVTvirus\x1b[93m joined the game\x1b[0m`.
# MCDR cleans them before reading the line; without that the join was never
# seen, the server looked empty forever and every `tellraw @a` was dropped
# (`plugins` stopped showing the other servers' chat on 9-dic).
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

# `<TVTvirus> hello`, which is what a player saying something looks like. Since 1.19
# the server writes `[Not Secure] ` in front when the message is not signed (an offline
# mode server, or one behind a proxy). MCDR reads both, and so do its plugins.
CHAT = re.compile(r"^(?:\[Not Secure\] )?<(?P<player>[^>]+)> (?P<message>.*)$")

# `[w4ve-companion] <TVTvirus> !!w4ve status`: what the companion plugin logs when a player
# runs `/w4ve status`. Treated as that player typing the `!!` line, without it going to public
# chat. The hyphen is the point: no Minecraft name has one, so `/say` cannot forge the prefix
# the way a player called "W4VE" could forge `[W4VE]`. Only `!!` lines, nothing else.
COMPANION = re.compile(r"^\[w4ve-companion\] <(?P<player>[A-Za-z0-9_]{1,16})> (?P<message>!!.*)$")

# `TVTvirus joined the game`, and the same with a login address in front.
# Only ever matched against a line the *server* wrote: a player typing "X
# joined the game" in chat arrives with `player` already set, so it cannot
# forge somebody else's join. Anything after it is allowed, because mods add
# to this line: MineWaveCarpet says "bot_x joined the game (spawned by Hugo)".
JOINED = re.compile(r"^(?P<player>[^ <\[]+)(\[[^\]]*\])? joined the game( \(.*\))?$")
LEFT = re.compile(r"^(?P<player>[^ <\[]+)(\[[^\]]*\])? left the game( \(.*\))?$")

# `TVTvirus[/1.2.3.4:5678] logged in with entity id 1584 at (...)`: the line
# MCDR reads joins from, and the better one. It comes first, nobody rewrites
# it, and it carries the address: Carpet's fake players log in from `local`.
LOGGED_IN = re.compile(
    r"^(?P<player>[^ <\[]+)\[(?P<address>[^\]]*)\] logged in with entity id \d+")
# `UUID of player TVTvirus is 466a0fbd-...`, printed while logging in (not
# for Carpet bots, which never authenticate).
UUID_OF = re.compile(r"^UUID of player (?P<player>[^ ]+) is (?P<uuid>[0-9a-fA-F-]{32,36})$")
STARTING = re.compile(r"^Starting minecraft server version ")


def player_event(info):
    """`("joined", name)`, `("left", name)`, or None, from one line alone.

    Stateless and kept for whoever only has a line. `PlayerTracker` is what
    the hosts use: it reads the login line and does not fire twice.
    """
    if info.player is not None or not info.content:
        return None
    match = LOGGED_IN.match(info.content) or JOINED.match(info.content)
    if match:
        return "joined", match.group("player")
    match = LEFT.match(info.content)
    if match:
        return "left", match.group("player")
    return None


class PlayerTracker:
    """Who is on the server, from its console, and the joins and leaves.

    A join is the login line, the way MCDR has always read it; "joined the
    game" is only a fallback for a server that did not print one, and never
    a second join. What it knows of each player is `name`, `uuid` (empty if
    the console never said it) and `bot`: logged in from `local`, which is
    what Carpet's fake players do, so it holds whatever the bot is called.
    Not thread safe: feed it from one thread.
    """

    def __init__(self):
        self.online = {}        # name -> {"name", "uuid", "bot"}
        self._uuids = {}        # name -> uuid, seen before the login line

    def reset(self):
        """The server stopped or started again: nobody is on it."""
        self.online.clear()
        self._uuids.clear()

    def feed(self, info):
        """What this line means: ("joined"|"left", name) or None."""
        if info.player is not None or not info.content:
            return None
        content = info.content
        if STARTING.match(content):
            self.reset()
            return None
        match = UUID_OF.match(content)
        if match:
            if len(self._uuids) < 256:
                self._uuids[match.group("player")] = match.group("uuid").replace("-", "").lower()
            return None
        match = LOGGED_IN.match(content)
        if match:
            name = match.group("player")
            self.online[name] = {"name": name, "uuid": self._uuids.pop(name, ""),
                                 "bot": match.group("address").strip().lower() == "local"}
            return "joined", name
        match = JOINED.match(content)
        if match:
            name = match.group("player")
            if name in self.online:
                return None             # already announced by its login line
            self.online[name] = {"name": name, "uuid": self._uuids.pop(name, ""), "bot": False}
            return "joined", name
        match = LEFT.match(content)
        if match:
            name = match.group("player")
            self.online.pop(name, None)
            self._uuids.pop(name, None)
            return "left", name
        return None

    LIST = re.compile(r"There are \d+ of a max(?: of)? \d+ players online:(?P<names>.*)", re.S)

    def seed_from_list(self, answer):
        """Fill an empty tracker from what `list` answered (a guardian that took
        over a running server never saw those logins). Who is a bot is then a
        guess by name; it becomes exact the next time they log in. True if seeded."""
        match = self.LIST.search(answer or "")
        if self.online or match is None:
            return False
        names = match.group("names").split("There are ", 1)[0]
        for name in (n.strip() for n in names.split(",")):
            if re.fullmatch(r"[A-Za-z0-9_.*-]{1,32}", name):
                bot = bool(re.search(r"^bot_|_bot$", name, re.I))
                self.online[name] = {"name": name, "uuid": "", "bot": bot}
        return True

    def players(self):
        """Everybody on the server now, sorted by name."""
        return [dict(self.online[name]) for name in sorted(self.online, key=str.lower)]


CONSOLE_SOURCE = 0
SERVER_SOURCE = 1


class Info:

    def __init__(self, raw="", content="", player=None, source=SERVER_SOURCE,
                 hour=None, minute=None, second=None, logging_level=None):
        self.raw_content = raw
        self.content = content
        self.player = player
        self.source = source
        self.hour = hour
        self.min = minute
        self.sec = second
        self.logging_level = logging_level
        # Set when a plugin claims the line so nothing else acts on it.
        self._cancelled = False

    # -------------------------------------------------------------- what it is

    @property
    def is_from_server(self):
        return self.source == SERVER_SOURCE

    @property
    def is_from_console(self):
        return self.source == CONSOLE_SOURCE

    @property
    def is_player(self):
        """A player said this in chat."""
        return self.player is not None

    @property
    def is_user(self):
        """A person typed this: a player in chat, or whoever has the console."""
        return self.is_player or self.is_from_console

    def get_server(self):
        return None

    def cancel_send_to_server(self):
        self._cancelled = True

    def is_send_to_server_cancelled(self):
        return self._cancelled

    def __repr__(self):
        return "<Info %s%r>" % ("from %s " % self.player if self.player else "",
                                self.content)


def parse_console(text):
    """A line somebody typed into the console."""
    return Info(raw=text, content=text, source=CONSOLE_SOURCE)


def parse_server_line(line):
    """One line of server output, whatever flavour wrote it."""
    raw = line
    line = ANSI.sub("", line)
    match = VANILLA.match(line) or BUKKIT.match(line)
    if not match:
        # Output that does not look like a log line is still output: give the
        # plugin the whole thing rather than nothing.
        return Info(raw=raw, content=line)
    groups = match.groupdict()
    content = groups["content"]
    player = None
    said = CHAT.match(content) or COMPANION.match(content)
    if said:
        player = said.group("player")
        content = said.group("message")
    return Info(raw=raw, content=content, player=player,
                hour=int(groups["hour"]), minute=int(groups["min"]),
                second=int(groups["sec"]), logging_level=groups["level"])
