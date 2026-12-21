#!/usr/bin/env python3
"""w4ve, the command line for the W4VE catalog.

    w4ve init                 write a w4ve.toml for this server
    w4ve adopt                write down what the server already has
    w4ve list                 what the catalog has
    w4ve search <text>        find a piece
    w4ve info <id>            everything known about one piece
    w4ve install <id...>      download it and put it where it goes
    w4ve update [id...]       move to the newest version and write it down
    w4ve remove <id...>       take it out
    w4ve sync                 leave the server exactly as w4ve.toml says
    w4ve status               versions, pending restart, health at a glance
    w4ve doctor               find what is wrong before the server does
    w4ve profiles             curated sets of pieces
    w4ve pack <folder>        build a .w4ve out of a folder
    w4ve plugins              what MCDR plugins this server has
    w4ve install <file.w4ve>  install a package, second half included

And the runtime side, RFC-0001:

    w4ve run                  own the server: start it and watch it
    w4ve start | stop         with a guardian already up
    w4ve console              attach to the live console, detach without harm
    w4ve logs                 console and journal, with --follow

Standard library only, on purpose: it has to run on a server without installing
anything first, and be editable by someone who is not a programmer. Same rule
as the registry's build.py. The catalog lives here in one file; `runtime.py`
and `package.py` sit next to it and are imported only if they are there, so a
bare `w4ve.py` still installs mods.

Two files hold the state of a server:

    w4ve.toml         you edit this. It says what the server should have.
    w4ve/state.json   generated. It says what the server actually has.

If they disagree, `w4ve sync` makes the second one match the first.
"""

import argparse
import contextlib
import difflib
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

VERSION = "1.1.0"
USER_AGENT = f"w4ve/{VERSION} (+https://w4ve.xyz)"

# The published catalog. Override with --index or W4VE_INDEX, which is how you
# work against a local registry checkout while editing pieces.toml.
DEFAULT_INDEX = ("https://raw.githubusercontent.com/CodeW4VE/registry/"
                 "main/index.json")
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME",
                                Path.home() / ".cache")) / "w4ve"
CACHE_TTL = 6 * 3600

# Where each kind of piece goes when the catalog does not say. The catalog's
# install_dir wins; this is the fallback so a new piece type does not silently
# land in the wrong folder.
DEFAULT_DIRS = {
    "fabric-mod": "mods",
    "mcdr-plugin": "plugins",
    "datapack": "world/datapacks",
    "resourcepack": "resourcepacks",
}

# Types the CLI refuses to install: they are infrastructure or code you run
# elsewhere, not something you drop into a server folder.
NOT_INSTALLABLE = {
    "discord-bot": "a bot you host yourself, not a server file",
    # `service` used to mean "infrastructure, not a product". A piece whose
    # second half is a process is now installable like anything else, so the
    # word it needed is `w4ve-package`, below.
    "service": "infrastructure, not a product",
    "runtime": "install it with pip, not into a server folder",
    "library": "a dependency for building mods, not for running one",
    "tool": "you are looking at it",
}

# Release assets that are never what you want installed.
JUNK_SUFFIXES = ("-sources.jar", "-dev.jar", "-javadoc.jar", "-api.jar",
                 ".asc", ".sig", ".txt", ".md")

VERSION_TOKEN = re.compile(r"\d+\.\d+(?:\.\d+)?")


# --------------------------------------------------------------------- output

from terminalui import Output, Palette, Progress, Style as Out, WAVE, wave_lines
from terminalui import plain, read_line, GoBack, tr


def banner():
    if os.environ.get('W4VE_BANNER_SHOWN') != '1':
        Output().banner(VERSION)


def say(text=""):
    Output().write(text)


def problem(text):
    sys.stdout.flush()
    progress = Output.active.get(id(sys.stdout))
    if progress:
        progress.finish()
    output = Output(sys.stderr)
    # The red ✗ already says "error"; plain ASCII terminals keep the word.
    prefix = '' if output.symbol('bad') == '✗' else 'error: '
    output.write(output.mark('bad', prefix + str(text)))
    commands = re.findall(r'`(w4ve [^`]+)`', str(text))
    if commands:
        output.next(commands[0])


def note(text):
    Output().write(Output().mark('warn', text))


_download_task = threading.local()


@contextlib.contextmanager
def task(label, step, total):
    progress = Progress(label, step, total)
    previous = getattr(_download_task, 'current', None)
    _download_task.current = progress
    progress.update(0)
    try:
        yield progress
    finally:
        progress.finish()
        _download_task.current = previous


def ask(question, default=False):
    """One validated yes/no vocabulary; scripts keep the conservative default."""
    if not sys.stdin.isatty():
        return default
    while True:
        try:
            answer = read_line(Output().prompt(question, 'yes' if default else 'no', '1) Yes   2) No'),
                               default='yes' if default else 'no', options=('yes', 'no')).strip().lower()
        except EOFError:
            say()
            return False
        if not answer:
            return default
        if answer in ('1', 's', 'si', 'sí', 'y', 'yes'):
            return True
        if answer in ('2', 'n', 'no'):
            return False
        problem('choose 1 (yes) or 2 (no); this answer was not understood')


# ------------------------------------------------------------------- versions

def vtuple(version):
    """Comparable tuple out of a version string.

    Only the first real version number matters: `1.13.1-w4ve.1` sorts next to
    `1.13.1`, which is what we want for our fork tags. The suffix breaks ties
    so the fork counts as newer than the upstream release it is built on.
    """
    version = str(version or "").lstrip("vV")
    # Skip the Minecraft version some projects put first: Lithium ships
    # `mc1.21-0.13.1`, where the number that orders releases is the second one.
    chosen = None
    for match in VERSION_TOKEN.finditer(version):
        before = version[:match.start()].lower()
        if before.endswith("mc") or before.endswith("mc-"):
            continue
        chosen = match
        break
    chosen = chosen or VERSION_TOKEN.search(version)
    numbers = tuple(int(n) for n in chosen.group(0).split(".")) if chosen else (0,)
    numbers = numbers + (0,) * (3 - len(numbers))
    tail = version[chosen.end():] if chosen else version
    # `shapeboard-1.7.0+26.2` is not newer than `1.7.0`: the `+` half says
    # which Minecraft it was built for, not which release it is. A `-w4ve.1`
    # suffix does count, because that one really is a build of ours on top.
    tail = tail.split("+", 1)[0]
    return numbers, tail


def newer(a, b):
    return vtuple(a) > vtuple(b)


def mc_matches(spec, version, exclude=()):
    """Does `version` fall inside a range like '>=1.21 <1.22'?

    Ranges, not lists, because listing every 1.21.x by hand is how Beaconator
    ended up with four build pipelines. An empty spec means "we do not know",
    which is not the same as "no": callers decide what to do with that.
    """
    if version in (exclude or ()):
        return False
    if not spec:
        return None
    target = vtuple(version)[0]
    for token in str(spec).split():
        token = token.strip(",")
        if token in ("*", "any"):
            continue
        match = re.match(r"(>=|<=|==|=|>|<|\^|~)?\s*(\d[\d.]*)", token)
        if not match:
            continue
        op, bound = match.group(1) or "==", vtuple(match.group(2))[0]
        # A bare '1.21' bound means the 1.21 line, so 1.21.4 is inside it.
        loose = len(match.group(2).split(".")) < len(str(version).split("."))
        if op in (">=",) and not target >= bound:
            return False
        if op == ">" and not target > bound:
            return False
        if op in ("<=",) and not target <= bound:
            return False
        if op == "<" and not target < bound:
            return False
        if op in ("==", "="):
            if loose:
                if target[:len(bound)] != bound[:len(bound)]:
                    return False
            elif target != bound:
                return False
        if op in ("^", "~") and target[0] != bound[0]:
            return False
    return True


def mod_declares_mc(spec, mc):
    """Whether a mod's own `depends.minecraft` covers this version.

    A list means alternatives, so any one of them matching is enough. The `~`
    and `^` of Fabric are near enough to `>=` for the only question we ask
    here, which is whether to warn a human.
    """
    if not spec:
        return None
    options = spec if isinstance(spec, list) else [spec]
    results = [mc_matches(str(option).replace("~", ">=").replace("^", ">="), mc)
               for option in options]
    if any(result is True for result in results):
        return True
    return False if any(result is False for result in results) else None


def looks_like_mc(token):
    """Whether a version number could be a Minecraft version at all.

    `ripdeepslate-1.0.0.jar` carries one version number and it is the mod's
    own. Reading it as a Minecraft version made the CLI announce there was no
    build for 1.21, about a jar that has only ever been built for 1.21.
    """
    numbers = vtuple(token)[0]
    return (numbers[0] == 1 and numbers[1] >= 14) or numbers[0] >= 25


def mc_versions_in(filename):
    return [t for t in VERSION_TOKEN.findall(filename) if looks_like_mc(t)]


def nearest_of_line(versions, mc):
    """The closest version of mc's own line at or below it, or None.

    `1.21` for a `1.21.1` server: the same rule as the WaveChat jar a hub
    offers. Only ever a candidate; the jar's own `depends.minecraft` decides
    once it is here (install_one checks it before keeping the file).
    """
    if not mc:
        return None
    family = ".".join(str(mc).split(".")[:2])
    near = [v for v in versions
            if (v == family or v.startswith(family + ".")) and vtuple(v) <= vtuple(mc)]
    return max(near, key=vtuple) if near else None


def name_mentions_mc(filename, mc):
    """True when a file name carries exactly this Minecraft version.

    Exact on purpose: `shapeboard-1.6.0+1.21.jar` is not a build for 1.21.4,
    and a substring check would happily install it there.
    """
    return mc in mc_versions_in(filename)


# --------------------------------------------------------------------- config

def read_toml(path):
    try:
        import tomllib
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except ModuleNotFoundError:
        return _toml_lite(Path(path).read_text(encoding="utf-8"))


def toml_value(value):
    """One value, written as TOML rather than as JSON.

    They agree on strings, numbers, booleans and lists, and they disagree on
    exactly one thing that matters here: a table. JSON says `{"A": "b"}` and
    TOML says `{A = "b"}`, and writing the JSON one into w4ve.toml does not
    break that line, it breaks **the whole file** for every reader after it.
    Found by a test the day `env` became something a package could declare.
    """
    if isinstance(value, dict):
        inside = ", ".join("%s = %s" % (key, toml_value(item))
                           for key, item in value.items())
        return "{%s}" % inside
    if isinstance(value, (list, tuple)):
        return "[%s]" % ", ".join(toml_value(item) for item in value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    return json.dumps(str(value))


def _inline_table(text):
    """`{A = "b", C = 1}` -> dict, for Python 3.9 which has no tomllib."""
    out, depth, current = {}, 0, ""
    parts = []
    for char in text[1:-1]:
        if char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    if current.strip():
        parts.append(current)
    for part in parts:
        if "=" not in part:
            continue
        key, raw = part.split("=", 1)
        out[key.strip().strip('"')] = raw.strip().strip('"')
    return out


def _toml_lite(text):
    """Enough TOML for w4ve.toml, for Python older than 3.11.

    Sections, strings, numbers, booleans and flat lists. If someone writes
    something fancier than that in a w4ve.toml, the file is too clever.
    """
    data, section = {}, None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip() if not raw.strip().startswith("#") else ""
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = data
            for part in line[1:-1].split("."):
                section = section.setdefault(part.strip().strip('"'), {})
            continue
        if "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        key = key.strip('"')
        if value.startswith("{") and value.endswith("}"):
            # An inline table: `env = {A = "b"}`. This is what lets a service
            # carry an environment on Python 3.9, which is what the mirror runs.
            (section if section is not None else data)[key] = _inline_table(value)
            continue
        if value.startswith("[") and value.endswith("]"):
            parsed = [v.strip().strip('"\'') for v in value[1:-1].split(",") if v.strip()]
        elif value.lower() in ("true", "false"):
            parsed = value.lower() == "true"
        elif value.startswith(('"', "'")):
            parsed = value.strip("\"'")
        else:
            try:
                parsed = int(value)
            except ValueError:
                parsed = value
        (section if section is not None else data)[key] = parsed
    return data


TEMPLATE = """# {name}
# What this server has. You edit this file; `w4ve sync` makes the server obey.

[server]
kind     = "{kind}"          # server or client
mc       = "{mc}"
java     = "{java}"          # what the SERVER runs, not this machine
game_dir = "{game_dir}"          # subfolder Minecraft runs in, "server" under MCDR
# start = "java -Xms8G -Xmx8G -jar fabric-server-launch.jar nogui"
restart_policy = "on-failure" # restart crashes; stop after three failures in ten minutes
# restart = "docker restart -t 60 <container>"

[pieces]
# id = "version", or "*" for whatever is newest.
"""


def _realign(lines, start, end):
    """Line up the `=` of a section after adding an entry to it.

    A file that a person is meant to read should not drift out of shape every
    time a command writes a line into it. Comments and blank lines are left
    exactly where they were.
    """
    simple = [i for i in range(start, min(end, len(lines)))
              if "=" in lines[i] and not lines[i].strip().startswith("#")
              and lines[i].split("=")[0].strip()]
    if not simple:
        return lines
    width = max(len(lines[i].split("=")[0].strip()) for i in simple)
    for i in simple:
        key, _, value = lines[i].partition("=")
        lines[i] = f"{key.strip().ljust(width)} ={value.rstrip()}"
    return lines


class Server:
    """A folder with a w4ve.toml in it."""

    def __init__(self, root):
        self.root = Path(root)
        self.config_path = self.root / "w4ve.toml"
        self.state_path = self.root / "w4ve" / "state.json"
        self.config = read_toml(self.config_path) if self.config_path.exists() else {}
        self.state = self._load_state()

    @classmethod
    def find(cls, start=None):
        """Walk up looking for w4ve.toml, like git does with .git."""
        here = Path(start or os.environ.get("W4VE_SERVER") or Path.cwd()).resolve()
        for folder in [here, *here.parents]:
            if (folder / "w4ve.toml").exists():
                return cls(folder)
        return None

    # ------------------------------------------------------------- properties

    @property
    def kind(self):
        return self.config.get("server", {}).get("kind", "server")

    @property
    def mc(self):
        return self.config.get("server", {}).get("mc")

    @property
    def game_dir(self):
        """Subfolder Minecraft runs in. `server` under MCDR, `.` on its own."""
        return self.config.get("server", {}).get("game_dir", ".")

    @property
    def java(self):
        return str(self.config.get("server", {}).get("java") or "")

    @property
    def pins(self):
        return dict(self.config.get("pieces", {}))

    # ------------------------------------------------------------------ state

    def _load_state(self):
        """Read the state, and fall back to the last good copy if it is torn.

        Losing this file means w4ve no longer knows what it installed, so a
        half written one is not a reason to start from scratch: the previous
        copy is almost always right, and saying which one is being used beats
        silently forgetting a server.
        """
        for path, what in ((self.state_path, "w4ve/state.json"),
                           (self.state_path.with_suffix(".json.bak"),
                            "the previous copy of w4ve/state.json")):
            if not path.exists():
                continue
            try:
                return json.loads(path.read_text())
            except json.JSONDecodeError:
                note(f"{what} is unreadable")
        return {"schema": 1, "pieces": {}}

    def save_state(self):
        """Write it whole or not at all, keeping the copy it replaces.

        A power cut in the middle of `write_text` leaves a truncated file, and
        this is the file that says what the server has. Write to a temporary
        name, flush it to the disk itself, then rename: a rename is the one
        operation the filesystem promises is all or nothing.
        """
        # When a piece started waiting for a restart: any start of Minecraft
        # after this moment loads it, whoever asked for that start (`settle_pending`).
        for entry in self.state.get("pieces", {}).values():
            if entry.get("pending_restart"):
                entry.setdefault("pending_since", time.time())
            else:
                entry.pop("pending_since", None)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        if self.state_path.exists():
            shutil.copy2(self.state_path, self.state_path.with_suffix(".json.bak"))
        tmp = self.state_path.with_suffix(".json.writing")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(self.state, indent=2) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.state_path)

    def installed(self, pid):
        return self.state["pieces"].get(pid)

    @property
    def pending(self):
        return [pid for pid, entry in self.state["pieces"].items()
                if entry.get("pending_restart")]

    def clear_pending(self):
        for entry in self.state["pieces"].values():
            entry.pop("pending_restart", None)
        self.save_state()

    # ------------------------------------------------------- editing the toml

    def set_pin(self, pid, version):
        """Write `id = "version"` into [pieces], keeping comments and layout.

        Text surgery instead of a TOML writer because this file is meant to be
        read and edited by a person: rewriting it from a parsed dict would eat
        every comment they left themselves.
        """
        if not self.config_path.exists():
            return
        lines = self.config_path.read_text(encoding="utf-8").splitlines()
        start, end = None, len(lines)
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped == "[pieces]":
                start = i
            elif start is not None and stripped.startswith("[") and i > start:
                end = i
                break
        entry_re = re.compile(rf"^(\s*){re.escape(pid)}(\s*)=")
        if start is not None:
            for i in range(start + 1, end):
                if entry_re.match(lines[i]):
                    indent, pad = entry_re.match(lines[i]).groups()
                    comment = lines[i].split("#", 1)
                    tail = f"  #{comment[1]}" if len(comment) > 1 else ""
                    lines[i] = f'{indent}{pid}{pad}= "{version}"{tail}'
                    self._write_lines(lines)
                    return
            insert = end
            while insert > start + 1 and not lines[insert - 1].strip():
                insert -= 1
            lines.insert(insert, f'{pid} = "{version}"')
            lines = _realign(lines, start + 1, end + 1)
        else:
            lines += ["", "[pieces]", f'{pid} = "{version}"']
        self._write_lines(lines)

    def set_service(self, name, fields, owner=""):
        """Write a `[services.<name>]` block a person can read and edit.

        Services live in w4ve.toml and not in generated state on purpose: the
        second half of a piece is something an operator has to be able to see,
        comment and change by hand, in the same file as everything else about
        this server.
        """
        old = (self.config.get("services") or {}).get(name) or {}
        if old.get("w4ve_events") != fields.get("w4ve_events"):
            from api import Tokens
            Tokens(self.root).service_events(name, None)
        self._set_block("services", name, fields, owner)

    def set_watch(self, name, fields, owner=""):
        """Same idea for `[watch.<name>]`: a line to look for and what to do."""
        self._set_block("watch", name, fields, owner)

    def set_http(self, name, fields, owner=""):
        """`[http.<name>]`: a path on the public side, served or proxied."""
        self._set_block("http", name, fields, owner)

    def set_storage(self, name, fields, owner=""):
        """`[storage.<name>]`: a folder with a ceiling and a way to make room."""
        self._set_block("storage", name, fields, owner)

    def set_timer(self, name, fields, owner=""):
        """`[timer.<name>]`: something to run again, watched instead of cron'd."""
        self._set_block("timer", name, fields, owner)

    def remove_block(self, section, name):
        """Take out any one block, whatever section it is in."""
        self._remove_block(section, name)

    # ---------------------------------------------------------------- settings

    def settings_module(self):
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import piecesettings
            return piecesettings
        except ImportError:
            return None

    def settings_of(self, pid):
        """What has already been answered for this piece, secrets included.

        Secrets come back too because the caller is usually about to decide
        whether anything is still missing, and a token that is set is not
        missing. Nothing here prints them.
        """
        values = dict((self.config.get("settings") or {}).get(pid) or {})
        module = self.settings_module()
        if module:
            values.update(module.Secrets(self.root).all_for(pid))
        return values

    def plain_settings(self, pid):
        """Only what is in the toml: safe to print, safe to log."""
        return dict((self.config.get("settings") or {}).get(pid) or {})

    def secrets_of(self, pid):
        module = self.settings_module()
        return module.Secrets(self.root).all_for(pid) if module else {}

    def set_setting(self, pid, name, value, declarations=(), owner=""):
        """Write one answer where it belongs, and nowhere else."""
        module = self.settings_module()
        declaration = next((d for d in declarations if d.name == name), None)
        if declaration is not None and declaration.secret:
            store = module.Secrets(self.root)
            if value == '' and not declaration.required:
                store.forget(pid, name)
            else:
                store.set(pid, name, value)
            return
        values = self.plain_settings(pid)
        values[name] = value
        self.write_settings(pid, values, declarations, owner)

    def write_settings(self, pid, values, declarations=(), owner=""):
        """Rewrite `[settings.<piece>]` with the help text as comments.

        Comments and layout are not preserved here, unlike everywhere else in
        this file, because this block **is** generated from the declarations:
        the comments are the piece's own help, and regenerating them is how a
        new version of a piece explains a new option to somebody who installed
        the old one.
        """
        module = self.settings_module()
        if module is None or not self.config_path.exists():
            return
        declarations = list(declarations)
        # Anything with a default is written out with it, even if nobody was
        # asked. A value you cannot see is a value you cannot change, and the
        # whole point of this file is that somebody opens it and edits it.
        values = dict(values)
        for declaration in declarations:
            if (not declaration.secret and declaration.name not in values
                    and declaration.default is not None):
                values[declaration.name] = declaration.default
        known = {d.name for d in declarations}
        # Anything the operator added by hand that the piece does not declare
        # is kept: guessing it is rubbish is how a tool eats somebody's work.
        extra = {k: v for k, v in values.items() if k not in known}
        block = module.toml_block(pid, declarations, values, owner)
        if extra:
            block += "\n\n# Kept as you left it (not declared by this piece):\n"
            block += "\n".join("%s = %s" % (k, toml_value(v))
                               for k, v in sorted(extra.items()))
        self._replace_section("settings", pid, block)

    def forget_secrets(self, pid):
        module = self.settings_module()
        if module:
            module.Secrets(self.root).forget(pid)

    def _replace_section(self, section, name, block):
        self._remove_block(section, name)
        text = self.config_path.read_text(encoding="utf-8")
        self.config_path.write_text(text.rstrip("\n") + "\n\n" + block + "\n",
                                    encoding="utf-8")
        self.config = read_toml(self.config_path)

    def _set_block(self, section, name, fields, owner=""):
        if not self.config_path.exists():
            return
        text = self.config_path.read_text(encoding="utf-8")
        if re.search(rf"^\[{section}\.{re.escape(name)}\]", text, re.M):
            self._remove_block(section, name)
            text = self.config_path.read_text(encoding="utf-8")
        header = f"[{section}.{name}]"
        if owner:
            header += f"  # installed by {owner}"
        lines = [header]
        width = max(len(key) for key in fields)
        for key, value in fields.items():
            lines.append(f"{key.ljust(width)} = {toml_value(value)}")
        block = "\n".join(lines)
        text = text.rstrip("\n") + "\n\n" + block + "\n"
        self.config_path.write_text(text, encoding="utf-8")
        self.config = read_toml(self.config_path)

    def remove_service(self, name):
        from api import Tokens
        Tokens(self.root).revoke("service:" + name)
        Tokens(self.root).service_events(name, None)
        self._remove_block("services", name)

    def remove_watch(self, name):
        self._remove_block("watch", name)

    def _remove_block(self, section, name):
        """Take the block out, and only that block."""
        if not self.config_path.exists():
            return
        lines = self.config_path.read_text(encoding="utf-8").splitlines()
        start = None
        for i, line in enumerate(lines):
            if re.match(rf"^\[{section}\.{re.escape(name)}\]", line.strip()):
                start = i
                break
        if start is None:
            return
        end = len(lines)
        for i in range(start + 1, len(lines)):
            if lines[i].strip().startswith("["):
                end = i
                break
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        while start > 0 and not lines[start - 1].strip():
            start -= 1
        del lines[start:end]
        self.config_path.write_text("\n".join(lines).rstrip("\n") + "\n",
                                    encoding="utf-8")
        self.config = read_toml(self.config_path)

    def remove_pin(self, pid):
        if not self.config_path.exists():
            return
        entry_re = re.compile(rf"^\s*{re.escape(pid)}\s*=")
        lines = [line for line in
                 self.config_path.read_text(encoding="utf-8").splitlines()
                 if not entry_re.match(line)]
        self._write_lines(lines)

    def _write_lines(self, lines):
        self.config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.config = read_toml(self.config_path)


# -------------------------------------------------------------------- catalog

def fetch(url, timeout=60):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def load_index(source=None, refresh=False, optional=False):
    """The catalog, from a local path or over HTTP, cached for a few hours."""
    source = source or os.environ.get("W4VE_INDEX") or DEFAULT_INDEX
    local = Path(source).expanduser()
    if not str(source).startswith(("http://", "https://")):
        if not local.exists():
            problem(f"no index at {local}")
            sys.exit(2)
        return json.loads(local.read_text())

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # One cache per catalog address: with a single file, pointing W4VE_INDEX
    # at another catalog kept answering from the old one for hours (20-dic).
    cached = CACHE_DIR / ("index.json" if source == DEFAULT_INDEX else
                          "index-" + hashlib.sha256(source.encode()).hexdigest()[:12] + ".json")
    fresh = cached.exists() and time.time() - cached.stat().st_mtime < CACHE_TTL
    if fresh and not refresh:
        return json.loads(cached.read_text())
    try:
        raw = fetch(source)
        cached.write_bytes(raw)
        return json.loads(raw)
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        if cached.exists():
            note(f"catalog unreachable ({err}), using the cached copy")
            return json.loads(cached.read_text())
        if optional:
            return None
        problem(f"cannot reach the catalog: {err}")
        sys.exit(2)


def get_piece(index, pid):
    piece = index["pieces"].get(pid)
    if piece:
        return piece
    # A typo should not send you back to the docs.
    close = [k for k in index["pieces"] if pid.lower() in k.lower()]
    close += [k for k in difflib.get_close_matches(pid, index["pieces"], 3, 0.6)
              if k not in close]
    problem(f"unknown piece '{pid}'"
            + (f". Did you mean: {', '.join(close[:5])}?" if close else ""))
    return None


# ------------------------------------------------------------------ selection

def release_supports_mc(release, mc):
    """True, False, or None when nothing in the release says either way."""
    if not mc:
        return None
    versions = release.get("minecraft")
    if versions:
        return mc in versions
    named = [f for f in release.get("files", []) if mc_versions_in(f["name"])]
    if not named:
        return None  # nothing says either way, which is not a no
    return any(name_mentions_mc(f["name"], mc) for f in named)


def published_for(piece, mc):
    """Whether some release of this piece explicitly ships that Minecraft.

    The `mc` range in the catalog is a promise somebody typed; a release that
    names the version is a fact. When they disagree the fact wins, because the
    alternative is refusing to install a jar that exists: ShapeBoard said
    `>=1.21 <1.22` long after it started shipping a 26.2 build."""
    if not mc:
        return False
    return any(mc in (r.get("minecraft") or ())
               for r in piece.get("releases") or [])


def pick_release(piece, want=None, mc=None):
    """Which release to install, and why not, when there is none."""
    releases = piece.get("releases") or []
    if not releases:
        return None, "no downloadable release yet"
    if want and want != "*":
        for release in releases:
            if release["version"].lstrip("v") == want.lstrip("v"):
                return release, None
        # Same numbers, different dress: a mod says it is `1.64.0` inside its
        # own jar while its release is tagged `v1.64.0-mc1.21.1`. Both are the
        # same build, and refusing to see that breaks every adopted server.
        for release in releases:
            if vtuple(release["version"])[0] == vtuple(want)[0]:
                return release, None
        return None, (f"version {want} is not in the catalog "
                      f"(installed by hand? leaving it alone)")

    stable = [r for r in releases if not r.get("prerelease")] or releases
    if mc:
        exact = [r for r in stable if release_supports_mc(r, mc) is True]
        unknown = [r for r in stable if release_supports_mc(r, mc) is None]
        if exact:
            return exact[0], None
        if unknown:
            return unknown[0], None
        # 20-dic: w4ve-companion ships one `+1.21` jar that says `>=1.21`
        # inside, and a 1.21.1 server was told there was nothing for it.
        for release in stable:
            listed = list(release.get("minecraft") or ()) + [
                v for f in release.get("files", []) for v in mc_versions_in(f["name"])]
            if nearest_of_line(listed, mc):
                return release, None
        return None, f"no release for Minecraft {mc}"
    return stable[0], None


def pick_file(piece, release, mc=None, explicit=None):
    """Which asset of that release. Ambiguity is reported, never guessed."""
    files = [f for f in release.get("files", [])
             if not f["name"].lower().endswith(JUNK_SUFFIXES)]
    if not files:
        return None, "the release has no installable file"
    if explicit:
        files = [f for f in files if explicit in f["name"]]
        if not files:
            return None, f"no file matching '{explicit}'"
    if len(files) == 1:
        return files[0], None
    if mc:
        tagged = [f for f in files if name_mentions_mc(f["name"], mc)]
        if not tagged:
            near = nearest_of_line([v for f in files for v in mc_versions_in(f["name"])], mc)
            tagged = [f for f in files if near and near in mc_versions_in(f["name"])]
        if tagged:
            files = tagged
    if len(files) > 1:
        primary = [f for f in files if f.get("primary")]
        if primary:
            files = primary
    if len(files) == 1:
        return files[0], None
    names = ", ".join(f["name"] for f in files[:6])
    return None, f"several files match, pick one with --file: {names}"


def read_file_meta(path):
    """What a jar or plugin says about itself, from inside the file.

    File names lie: `ferritecore.jar`, `Carpet Extra.jar` and
    `ServerReplay-1.1.2+mc1.21 (1).jar` are all real files on a real server of
    ours. The manifest inside does not lie, and every Fabric mod and MCDR
    plugin carries one.
    """
    try:
        import zipfile
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if "fabric.mod.json" in names:
                # Some mods ship trailing commas or raw newlines in strings.
                raw = archive.read("fabric.mod.json").decode("utf-8", "replace")
                data = json.loads(re.sub(r",(\s*[}\]])", r"\1",
                                         raw.replace("\n", " ")))
                # `depends.minecraft` is a string in most mods and a list of
                # alternatives in others. Both are valid and both are in mods/.
                return {"id": data.get("id"), "version": data.get("version"),
                        "name": data.get("name"),
                        "mc": data.get("depends", {}).get("minecraft")}
            for candidate in ("mcdreforged.plugin.json", "plugin.json"):
                if candidate in names:
                    data = json.loads(archive.read(candidate))
                    return {"id": data.get("id"), "version": data.get("version"),
                            "name": data.get("name"), "mc": None}
    except Exception:
        # A file we cannot read is a file we say nothing about, never a crash.
        pass
    return None


def match_piece(index, meta, filename):
    """Which catalog piece a file on disk is, and which release, if known.

    The file name is checked first because when it matches, it also tells us
    the version the catalog calls this build, which is not always the version
    the mod calls itself.
    """
    for pid, piece in index["pieces"].items():
        for release in piece.get("releases", []):
            if any(f["name"] == filename for f in release.get("files", [])):
                return pid, release["version"]
    if meta and meta.get("id"):
        wanted = meta["id"].lower().replace("_", "-")
        for pid, piece in index["pieces"].items():
            candidates = {pid, (piece.get("modrinth") or "").lower(),
                          (piece.get("repo") or "").split("/")[-1].lower(),
                          (piece.get("name") or "").lower().replace(" ", "-")}
            if wanted in candidates - {""}:
                return pid, None
    return None, None


def mc_sensitive(piece):
    """Does this piece care which Minecraft the server runs?

    A jar does. A Python plugin does not: PrimeBackup 1.13.1 is the same file
    on every version, and filtering it by the numbers in its own file name is
    how it got dropped from a 1.21 server that could run it fine.
    """
    # A `.w4ve` carries every version at once and picks at install time, so
    # filtering its release by the server's Minecraft would hide the one file
    # that was going to work.
    return piece.get("type") in ("fabric-mod", "library", "datapack",
                                 "resourcepack")


def conflicts_of(piece):
    """Normalise `conflicts` into entries with versions.

    A bare id in the list means every version with every version, which is
    almost never true and is why the mirror got told its own working setup was
    broken. Entries with `mine` and `theirs` say what actually clashes.
    """
    entries = []
    for item in piece.get("conflicts", []) or []:
        if isinstance(item, str):
            entries.append({"with": item, "mine": None, "theirs": None,
                            "why": None})
        elif item.get("with"):
            entries.append({"with": item["with"], "mine": item.get("mine"),
                            "theirs": item.get("theirs"),
                            "why": item.get("why")})
    return entries


def clashes(entry, my_version, their_version):
    """True only when both versions fall inside the declared ranges."""
    for spec, version in ((entry["mine"], my_version),
                          (entry["theirs"], their_version)):
        if spec and version and mc_matches(spec, version) is False:
            return False
    return True


def newest_for(piece, server):
    """The newest version installable on THIS server, not in the world.

    `latest` in the catalog is Carpet 26.2. Offering that to a 1.21 server is
    offering to break it, which is worse than saying nothing.
    """
    release, _ = pick_release(piece, None,
                              server.mc if mc_sensitive(piece) else None)
    return release["version"] if release else None


def entry_files(server, entry):
    """Every file a piece owns, whichever way it got installed.

    A catalog piece is one file and knows its path. A package can be several
    files in several folders, and the ones under `w4ve/` belong to the runtime
    rather than to the game. Everything that walks over installed files goes
    through here so neither shape is a special case twice.
    """
    if entry.get("source") == "package":
        out = []
        for relative, digest in (entry.get("files") or {}).items():
            base = (server.root if relative.startswith("w4ve/")
                    else server.root / server.game_dir)
            out.append((relative, digest, base / relative))
        return out
    path = entry.get("path")
    if not path:
        return []
    return [(path, entry.get("sha256"), server.root / path)]


def install_dir_for(piece, server=None):
    """Where a piece goes, relative to the folder with the w4ve.toml.

    Under MCDR the game lives in a subfolder and the plugins do not: mods go
    to `server/mods` while plugins go to `plugins`. That is the layout of
    every server we run, so it is the layout the CLI has to understand.
    """
    folder = piece.get("install_dir") or DEFAULT_DIRS.get(piece.get("type")) \
        or "mods"
    game = (server.game_dir if server else ".")
    if game != "." and piece.get("type") != "mcdr-plugin":
        return f"{game}/{folder}"
    return folder


def applies_hot(piece):
    """Whether landing this file changes anything without a restart.

    Until pieces ship a w4ve.json declaring it per component, the type is the
    honest approximation: a jar always waits for the next boot, a Python
    plugin can be reloaded in place.
    """
    return piece.get("type") == "mcdr-plugin"


# ----------------------------------------------------------------- installing

def _umask():
    """Read the umask without leaving it changed. There is no way to ask."""
    current = os.umask(0o022)
    os.umask(current)
    return current


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(path, hashes):
    """Check whatever hash the source published. Modrinth gives sha1 and
    sha512, PyPI gives sha256, GitHub gives nothing."""
    for algorithm in ("sha512", "sha256", "sha1"):
        expected = (hashes or {}).get(algorithm)
        if not expected:
            continue
        digest = hashlib.new(algorithm)
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest() == expected, algorithm
    return None, None


def download(url, dest, expected_hashes=None, quiet=False):
    """Download to a temporary file, verify, then move into place.

    Never writes a partial file where a server would load it: a half
    downloaded jar in mods/ is a server that does not boot.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=dest.parent, suffix=".part")
    os.close(handle)
    temp = Path(temp)
    progress = getattr(_download_task, 'current', None)
    own_progress = progress is None and not quiet
    if own_progress:
        progress = Progress('Downloading ' + dest.name)
        progress.update(0)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            with open(temp, "wb") as fh:
                while True:
                    block = response.read(1 << 16)
                    if not block:
                        break
                    fh.write(block)
                    done += len(block)
                    if progress:
                        progress.update(done * 100 / total if total else None,
                                        detail=f'{done // 1024} KiB')
        good, algorithm = verify(temp, expected_hashes)
        if good is False:
            temp.unlink(missing_ok=True)
            return None, f"{algorithm} does not match, refusing to install"
        digest = sha256_of(temp)
        # mkstemp makes the file 0600. A jar the server process cannot read is
        # a server that boots without the mod, and in a container the game
        # runs as a different user than whoever ran this command.
        os.chmod(temp, 0o644 & ~_umask())
        shutil.move(str(temp), str(dest))
        if progress:
            progress.update(100)
        return digest, None
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        temp.unlink(missing_ok=True)
        return None, str(err)
    finally:
        if own_progress:
            progress.finish()


class SetupFailure(RuntimeError):
    pass


def install_catalog_package(server, pid, release, asset, dry_run, quiet):
    """Download a `.w4ve` from the catalog and install it as a package.

    Downloaded to a temporary file and never kept: the package is a delivery
    format, and leaving a copy of it in the server folder would be one more
    thing nobody knows whether they can delete.
    """
    current = server.installed(pid)
    if current and current.get("version") == release["version"]:
        return False, None
    if dry_run:
        version_from = current["version"] if current else "-"
        return True, f"{pid}  {version_from} -> {release['version']}  (package)"

    pkg = package_module()
    if pkg is None:
        return False, f"{pid}: this w4ve cannot read packages (package.py is missing)"

    folder = Path(tempfile.mkdtemp(prefix="w4ve-pkg-"))
    try:
        target = folder / asset["name"]
        _digest, err = download(asset["url"], target, asset.get("hashes"),
                                quiet=quiet)
        if err:
            return False, f"{pid}: {err}"
        # Straight through the same path as a package on disk, so a piece from
        # the catalog and a piece from a file cannot behave differently.
        args = argparse.Namespace(dry_run=False, force=True, yes=True,
                                  dir=str(server.root))
        code = install_packages(server, [target], args, report=False)
        if code:
            if Server(server.root).installed(pid):
                # 20-dic, clean Ubuntu: the piece was installed and configured
                # and only preparing its Python failed (no python3-venv), which
                # already printed the exact command. "installation failed, run
                # configure" contradicted it with a second, wrong next step.
                return True, None
            raise SetupFailure(f'{pid}: installation/setup failed; review the error above, then run `w4ve configure {pid}`')
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return True, None


def install_one(server, index, pid, want=None, explicit_file=None,
                dry_run=False, quiet=False):
    """Install or move a single piece. Returns (changed, message)."""
    piece = get_piece(index, pid)
    if not piece:
        return False, None

    kind = piece.get("type")
    if kind in NOT_INSTALLABLE:
        return False, f"{pid}: {NOT_INSTALLABLE[kind]}"

    side = piece.get("side", "both")
    if side != "both" and side != server.kind:
        return False, (f"{pid} is {side}-side and this is a {server.kind}. "
                       f"Install it in the other one.")

    supported = mc_matches(piece.get("mc"), server.mc, piece.get("mc_exclude", []))
    if supported is False and not published_for(piece, server.mc):
        return False, (f"{pid} supports Minecraft {piece['mc']}, "
                       f"this server is {server.mc}")

    mc = server.mc if mc_sensitive(piece) else None
    release, why = pick_release(piece, want, mc)
    if not release:
        return False, f"{pid}: {why}"
    asset, why = pick_file(piece, release, mc, explicit_file)
    if not asset:
        return False, f"{pid}: {why}"

    # A piece whose release is a `.w4ve` is a whole piece, not a file, and it
    # is what makes `w4ve install wavechat-server` mean the same as installing
    # the package by hand. Without this the catalog can only offer the half of
    # a piece that happens to be a jar, which is the gap this whole format
    # exists to close.
    if asset["name"].endswith(".w4ve"):
        return install_catalog_package(server, pid, release, asset, dry_run, quiet)

    current = server.installed(pid)
    if current and current.get("source") == "package":
        return False, (f"{pid} was installed from a .w4ve package; "
                       f"reinstall it with the package, not from the catalog")
    if current and (server.root / current["path"]).exists() \
            and vtuple(current["version"])[0] == vtuple(release["version"])[0]:
        # Right version, possibly under a different file name: an adopted
        # server has `Carpet Extra.jar`, the catalog calls it
        # `carpet-extra-1.21-1.4.148.jar`. Downloading the second one would
        # leave two copies of the same mod, which is a server that does not
        # boot. Having the version is what matters, not the file name.
        return False, None

    destination = server.root / install_dir_for(piece, server) / asset["name"]
    if dry_run:
        version_from = current["version"] if current else "-"
        return True, f"{pid}  {version_from} -> {release['version']}"

    digest, err = download(asset["url"], destination,
                           asset.get("hashes"), quiet=quiet)
    if err:
        return False, f"{pid}: {err}"
    if destination.suffix == ".jar":
        refused = refuse_jar(server, destination, current)
        if refused:
            with contextlib.suppress(OSError):
                destination.unlink()
            return False, f"{pid}: {refused}"

    # Remove the file the previous version left behind, but only if it is not
    # the one we just wrote (same name, new content, happens on reinstalls).
    if current:
        stale = server.root / current["path"]
        if stale.exists() and stale != destination:
            stale.unlink()

    server.state["pieces"][pid] = {
        "version": release["version"],
        "file": asset["name"],
        "path": str(destination.relative_to(server.root)),
        "sha256": digest,
        "source": release.get("source"),
        "url": asset["url"],
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if not applies_hot(piece):
        server.state["pieces"][pid]["pending_restart"] = True
    server.save_state()
    server.set_pin(pid, release["version"])

    how = "reload it in place" if applies_hot(piece) else "waits for restart"
    version_from = f"{current['version']} -> " if current else ""
    return True, f"{Out.sym('ok')} {pid}  {version_from}{release['version']}  " \
                 f"{Out.dim('(' + how + ')')}"


def jars_in_mods(server, skip=()):
    """(file, mod id) of every jar in mods/, by what the jars say."""
    mods = server.root / install_dir_for({"type": "fabric-mod"}, server)
    out = []
    if mods.is_dir():
        for jar in sorted(mods.glob("*.jar")):
            if jar.resolve() in skip:
                continue
            out.append((jar, (read_file_meta(jar) or {}).get("id")))
    return out


def refuse_jar(server, jar, current=None):
    """Why a jar just downloaded must not stay, or None.

    The two ways a catalog install used to break a server (banco, 20-dic): a
    jar for a Minecraft it does not declare, and a second copy of a mod that
    was already in mods/ without w4ve knowing (WaveChat brings fabric-api).
    """
    meta = read_file_meta(jar) or {}
    if server.mc and mod_declares_mc(meta.get("mc"), server.mc) is False:
        return (f"{jar.name} declares Minecraft {meta['mc']} and this server is "
                f"{server.mc}; nothing was changed")
    if meta.get("id"):
        mine = {jar.resolve()}
        if current:
            mine.add((server.root / current["path"]).resolve())
        twins = [other.name for other, mod in jars_in_mods(server, mine)
                 if mod == meta["id"]]
        if twins:
            return (f"mods/ already has it as {', '.join(twins)}, which w4ve did not "
                    f"install; `w4ve adopt` lets w4ve look after that one, or remove "
                    f"it and install again")
    return None


def resolve_deps(index, pids, server):
    """Requirements the server does not have yet. One level, on purpose: the
    day this needs backtracking, the catalog is the thing that is wrong."""
    missing, seen = [], set(pids)
    queue = list(pids)
    while queue:
        piece = index["pieces"].get(queue.pop())
        if not piece:
            continue
        for dep in piece.get("requires", []):
            if dep in seen or server.installed(dep) or dep in server.pins:
                continue
            # Already in mods/ by hand or by another piece (WaveChat puts
            # fabric-api there): it is present, so it is not missing.
            dep_mod = (index["pieces"].get(dep) or {}).get("mod_id", dep)
            if any(mod == dep_mod for _, mod in jars_in_mods(server)):
                continue
            if index["pieces"].get(dep, {}).get("type") in NOT_INSTALLABLE:
                continue
            seen.add(dep)
            missing.append(dep)
            queue.append(dep)
    return missing


def check_conflicts(index, wanted, server):
    """Clashes between what is about to be installed and what is already here.

    `wanted` maps id to the version being installed, or None for "the newest
    one". Versions matter: the answer for carpet-tis 1.64 is not the answer
    for 1.82.
    """
    found = []
    for pid, version in wanted.items():
        piece = index["pieces"].get(pid, {})
        mine = version or newest_for(piece, server)
        for entry in conflicts_of(piece):
            other = entry["with"]
            installed = server.installed(other)
            if other in wanted:
                theirs = wanted[other] or newest_for(
                    index["pieces"].get(other, {}), server)
            elif installed:
                theirs = installed["version"]
            else:
                continue
            if clashes(entry, mine, theirs):
                found.append((pid, other, entry.get("why")))
    return found


# ------------------------------------------------------------------- commands

def check_interrupted(server):
    """Clean up after an install that was killed, before doing anything else.

    Anything that touches this server has to run this first: a half applied
    piece is not a state anyone should be allowed to build on top of.
    """
    pkg = package_module()
    if pkg is None:
        return
    found = pkg.interrupted(server)
    if not found:
        return
    problem(f"an install of {found['piece']} {found['version']} was interrupted")
    result = pkg.roll_back_interrupted(server)
    if not result:
        return
    say(f"{Out.sym('ok')} rolled it back: "
        f"{len(result['undone'])} file{'s' if len(result['undone']) != 1 else ''} "
        f"removed, {len(result['restored'])} put back")
    for path in result["kept"]:
        note(f"could not undo {path}, look at it by hand")


def need_server(args):
    server = Server.find(getattr(args, "dir", None))
    if not server:
        known = [root for root in known_servers() if (root / 'w4ve.toml').is_file()]
        if known and not getattr(args, 'dir', None):
            # 4-nov: a command typed in ~ said "Run `w4ve init` first", and
            # following that made a second server in the home folder.
            problem("there is no server in this folder")
            say(f"  Yours is in {known[0]}" if len(known) == 1 else
                "  Yours are in: " + ', '.join(str(k) for k in known))
            again = shlex.join(['w4ve'] + sys.argv[1:]) if sys.argv[1:] else 'w4ve'
            Output(sys.stderr).then(f'cd {shlex.quote(str(known[0]))} && {again}')
        else:
            problem("no w4ve.toml here or above. Run `w4ve init` first.")
        sys.exit(2)
    return server


def servers_file():
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'w4ve' / 'servers'


def known_servers():
    """Folders where this user made or adopted a server, newest first."""
    with contextlib.suppress(OSError):
        seen = []
        for line in reversed(servers_file().read_text(encoding='utf-8').splitlines()):
            path = Path(line.strip())
            if line.strip() and path not in seen:
                seen.append(path)
        return seen
    return []


def remember_server(root):
    with contextlib.suppress(OSError):
        path = servers_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        known = path.read_text(encoding='utf-8').splitlines() if path.exists() else []
        if str(root) not in known:
            with path.open('a', encoding='utf-8') as stream:
                stream.write(str(root) + '\n')


# ------------------------------------------------------------ first contact
#
# `w4ve init` then `w4ve run` is the whole happy path. init looks before it
# writes: it says what it found, says what it is going to do, and only then
# does it. It never moves or deletes anything, and every question it asks has
# a flag, so a script gets the same result as a person.

FABRIC_META = "https://meta.fabricmc.net/v2/versions"
EULA_URL = "https://aka.ms/MinecraftEULA"
LAUNCHER = "fabric-server-launch.jar"


def detect_game_dir(root, mcdr):
    """Where the game runs, and why we think so.

    Getting this wrong is the quiet kind of wrong: jars land where Minecraft
    never reads, and a plugin writing a relative path writes it into the wrong
    folder and says nothing.

    ⚠️ MCDR's own config is asked FIRST, and it is the only one of these that
    is a statement rather than a guess. Looking for `server/mods` was the only
    test for a while, and it says "." for a vanilla server under MCDR, which is
    every one that runs no mods.
    """
    if mcdr and mcdr.get("working_directory"):
        return str(mcdr["working_directory"]).strip("/") or ".", "MCDR's config.yml says so"
    if (root / "server" / "mods").is_dir():
        return "server", "there is a server/mods here"
    if (root / "server").is_dir() and any((root / "server").glob("*.jar")):
        return "server", "the jar is in server/"
    return ".", ""


def detect_mc(game):
    """The Minecraft version a server folder runs, and how we know.

    In the order of how much each one is worth: what the server itself said
    the last time it started, then what the jars carry inside. A version
    guessed from a file name is not on the list on purpose: that is the
    mistake that read PrimeBackup-v1.13.1 as a Minecraft 1.13 plugin.
    """
    log = game / "logs" / "latest.log"
    if log.is_file():
        try:
            with open(log, encoding="utf-8", errors="replace") as handle:
                for _, line in zip(range(400), handle):
                    found = re.search(r"Starting minecraft server version (\S+)", line)
                    if found:
                        return found.group(1), "the server said so in logs/latest.log"
        except OSError:
            pass
    # Since 1.18 the vanilla jar unpacks itself into versions/<version>/.
    versions = game / "versions"
    if versions.is_dir():
        found = [d.name for d in versions.iterdir()
                 if d.is_dir() and any(d.glob("server-*.jar"))]
        if found:
            return max(found, key=vtuple), "versions/ has its server jar"
    for name in ("server.jar", "minecraft_server.jar"):
        jar = game / name
        if jar.is_file():
            try:
                with zipfile.ZipFile(jar) as archive:
                    data = json.loads(archive.read("version.json"))
                if data.get("id"):
                    return str(data["id"]), f"{name} carries it inside"
            except (OSError, KeyError, ValueError, zipfile.BadZipFile):
                pass
    return None, None


def detect_loader(game):
    if (game / LAUNCHER).is_file() or (game / ".fabric").is_dir():
        return "Fabric"
    if (game / "mods").is_dir():
        return "a modded server"
    if any(game.glob("*.jar")):
        return "vanilla, or a loader w4ve does not recognise"
    return None


def java_needed(mc):
    """The Java a Minecraft version wants, as a major version string."""
    version = vtuple(mc or "")[0]
    if version >= (26,):
        return "25"
    if version >= (1, 20, 5):
        return "21"
    if version >= (1, 18):
        return "17"
    return "8"


def java_on_path():
    """The major version of the `java` on this machine's PATH, or None.

    Reported, never written into w4ve.toml: on a host running containers the
    `java` here is not the one the server runs, and a wrong value written down
    makes `doctor` cry wolf forever.
    """
    java = shutil.which("java")
    if not java:
        return None
    try:
        result = subprocess.run([java, "-version"], capture_output=True,
                                text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r'version "(\d+)(?:\.(\d+))?', result.stderr + result.stdout)
    if not found:
        return None
    major = int(found.group(1))
    return 8 if major == 1 else major


def suggested_memory():
    """Gigabytes for -Xmx, leaving space for native memory and the hub."""
    limits = []
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    limits.append(int(line.split()[1]) * 1024)
    except (OSError, ValueError):
        pass
    # Both unified cgroups and the memory controller on older hosts. Also
    # resolve nested memberships: a service need not live at the mount root.
    paths = [Path('/sys/fs/cgroup/memory.max'),
             Path('/sys/fs/cgroup/memory/memory.limit_in_bytes')]
    try:
        for line in Path('/proc/self/cgroup').read_text().splitlines():
            _, controllers, membership = line.split(':', 2)
            relative = Path(membership.lstrip('/'))
            if '..' in relative.parts:
                continue
            mount = Path('/sys/fs/cgroup') if not controllers else Path('/sys/fs/cgroup/memory')
            if controllers and 'memory' not in controllers.split(','):
                continue
            current = mount / relative
            while current == mount or mount in current.parents:
                paths.append(current / ('memory.max' if not controllers else 'memory.limit_in_bytes'))
                if current == mount:
                    break
                current = current.parent
    except (OSError, ValueError):
        pass
    for path in paths:
        try:
            value = int(path.read_text().strip())
            if 0 < value < (1 << 60):  # v1 unlimited sentinel; v2 uses "max"
                limits.append(value)
        except (OSError, ValueError):
            pass
    if not limits:
        return 4
    # Never round UP to two GiB in a small container. Fractions are valid JVM
    # heap choices; render them as MiB when constructing the command below.
    budget = min(8192, int(min(limits) / (1024 * 1024) * .60))
    mib = max(1, budget) if budget < 128 else budget // 128 * 128
    return mib / 1024


def fabric_launcher_url(mc):
    """The newest stable Fabric server launcher for a Minecraft version."""
    loaders = json.loads(fetch(f"{FABRIC_META}/loader/{mc}", timeout=30))
    if not loaders:
        raise LookupError(f"Fabric has no loader for Minecraft {mc}")
    loader = next((entry["loader"]["version"] for entry in loaders
                   if entry.get("loader", {}).get("stable")),
                  loaders[0]["loader"]["version"])
    installers = json.loads(fetch(f"{FABRIC_META}/installer", timeout=30))
    installer = next((entry["version"] for entry in installers if entry.get("stable")),
                     installers[0]["version"])
    return f"{FABRIC_META}/loader/{mc}/{loader}/{installer}/server/jar", loader


def ask_text(question, default="", paths=False, options=()):
    """A line of text. Non interactive gets the default, like ask().

    Ctrl+C stops the command (it used to answer the default and carry on).
    """
    if not sys.stdin.isatty():
        return default
    try:
        answer = read_line(Output().prompt(question, default), default=default,
                           paths=paths, options=options).strip()
    except EOFError:
        say()
        return default
    return answer or default


def ask_eula():
    while True:
        try:
            answer = read_line(Output().prompt('Do you accept the Minecraft EULA? Type yes or no', 'no',
                                               'An explicit yes is needed to create your server.'),
                               options=('yes', 'no')).strip().lower()
        except EOFError:
            return False
        if answer in ('yes', 'y', 'si', 'sí'):
            return True
        if answer in ('no', 'n'):
            return False
        say('EULA not accepted. Enter does not accept it; type yes to accept or no to cancel.')


def runnable_here(root, command):
    """`command` as it has to be typed from where the person is standing.

    Found by the automated new-admin test: the installer made ~/server and
    said "w4ve run" to a shell sitting in ~, which answers "no w4ve.toml".
    And a shell that ran the installer does not have w4ve on PATH yet.
    """
    try:
        # The person's shell, not ours: after "Run it now?" this process may
        # have been started by `cd ~/server && ...` while their shell is still
        # in ~ (4-nov: the next pasted arrow ran in ~ and made a second server).
        here = Path(os.environ.get('W4VE_SHELL_CWD') or Path.cwd()).resolve()
        prefix = f'cd {shlex.quote(str(root))} && '
        if here != root and root not in here.parents and not command.startswith(prefix):
            command = prefix + command
    except OSError:
        pass
    if (command.startswith('w4ve ') or ' && w4ve ' in command) and shutil.which('w4ve') is None:
        # The shell that ran the installer has no PATH yet, and neither does a
        # shell that typed the full path (4-nov: `run` said "w4ve status" and
        # got "command not found"). The installer says where it put the
        # command; otherwise the launcher we were started through is it.
        installed = os.environ.get('W4VE_COMMAND') or launcher_path()
        if installed:
            command = command.replace('w4ve ', shlex.quote(installed) + ' ', 1)
    return command


def launcher_path():
    """The `w4ve` this process was started through, when that is a real file."""
    with contextlib.suppress(OSError, IndexError):
        path = Path(sys.argv[0])
        if path.name == 'w4ve' and path.is_file():
            return str(path.absolute())
    candidate = Path.home() / '.local' / 'bin' / 'w4ve'
    return str(candidate) if candidate.is_file() else None


def cmd_init(args, index):
    """Adopt the server in this folder, or make one. Look first, then act."""
    banner()
    interactive = sys.stdin.isatty() and not args.yes
    root = Path(args.dir or ".").expanduser().resolve()
    if interactive and not args.dir and not (root / 'w4ve.toml').exists():
        mcdr_here = read_mcdr_config(root)
        game_here, _ = detect_game_dir(root, mcdr_here)
        if not mcdr_here and not detect_loader(root / game_here):
            # Never the home folder itself by default (4-nov: Enter made a
            # server right in ~, next to everything else the person has).
            suggested = Path.home() / 'server' if root == Path.home().resolve() else root
            root = Path(ask_text('Server folder', str(suggested), paths=True)).expanduser().resolve()
    path = root / "w4ve.toml"
    if path.exists() and not args.force:
        problem(f"this folder is already set up ({path.name} is here)")
        say(Out.dim("    `w4ve status` says how it is, `w4ve doctor` what is wrong; "
                    "--force writes w4ve.toml again"))
        return 1
    create = getattr(args, "create", False)
    accept_eula = getattr(args, "accept_eula", False)

    mcdr = read_mcdr_config(root)
    start = (mcdr or {}).get("start_command") or ""
    game_dir, found = detect_game_dir(root, mcdr)
    game = root / game_dir
    detected, how = detect_mc(game)
    mc = args.mc or detected
    if mc and not re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,2}(?:\.[0-9]{1,2})?', mc):
        problem(f'invalid Minecraft version {mc!r}; use --mc 1.21.1 or --mc 26.3')
        return 2
    loader = detect_loader(game)
    mods = sorted(p.name for p in (game / "mods").glob("*.jar")) if (game / "mods").is_dir() else []
    plugins = sorted(p.name for p in (root / "plugins").iterdir()
                     if p.suffix in (".mcdr", ".pyz", ".py")) if (root / "plugins").is_dir() else []
    has_server = bool(start or loader)

    # 1. What is here. Said before anything is written, because the first
    # thing a tool says about your server is what decides if you trust it.
    say(Out.bold(f"Looking at {root}"))
    if args.client:
        say("  a game instance (client)")
    elif has_server:
        say(f"  a server: {loader or 'started by MCDR'}"
            + (f", game in {game_dir}/" if game_dir != "." else ""))
    else:
        say("  no Minecraft server here yet")
    if mcdr:
        say(f"  MCDReforged, with {len(plugins)} plugin{'s' if len(plugins) != 1 else ''}")
    if mc:
        say(f"  Minecraft {mc}" + (Out.dim(f"  ({how})") if not args.mc and how else ""))
    elif not create:
        say("  Minecraft version: could not tell")
    if mods:
        say(f"  {len(mods)} mod{'s' if len(mods) != 1 else ''} in {game_dir}/mods")
    if not args.client:
        java = java_on_path()
        wanted = java_needed(mc) if mc else None
        if java is None:
            say(f"  Java: none on this machine's PATH"
                + (f" (Minecraft {mc} needs {wanted})" if wanted else ""))
        elif wanted and java < int(wanted):
            say(f"  Java {java} here, {Out.warn(f'Minecraft {mc} needs {wanted}')}")
        else:
            say(f"  Java {java}")

    # 2. A folder with nothing in it: offer to make the server, never assume.
    if not has_server and not args.client and not create:
        if interactive:
            say()
            create = ask("Make a new Fabric server here?", default=True)
        else:
            say(Out.dim("  `w4ve init --create --mc <version> --accept-eula` makes one"))
    asked_version = bool(create and not mc and interactive)
    if create and not mc and not interactive:
        problem("say which Minecraft version to make: --mc 1.21")
        return 2
    memory = getattr(args, 'memory', None)
    if memory is not None and (not math.isfinite(float(memory)) or float(memory) <= 0):
        problem('--memory must be a positive number of GiB, such as 1.5 or 3')
        return 2
    memory = suggested_memory() if memory is None else memory
    if create:
        heap_mib = int(float(memory) * 1024)
        start = f"java -Xms{min(512, heap_mib)}M -Xmx{heap_mib}M -jar {LAUNCHER} nogui"
    if not mc and not asked_version:
        mc = "1.21"
        note("could not tell the Minecraft version, writing 1.21: "
             "change `mc` in w4ve.toml if it is another one")
    adopting = bool(index and (mods or plugins))

    # Version, plan and EULA are steps: Esc at one goes back to the one
    # before (asked for on 4-nov), Esc at the first leaves without writing.
    step = 'version' if asked_version else 'plan'
    while True:
        try:
            if step == 'version':
                say()
                say('1) Minecraft 1.21.1 (recommended)')
                say('2) Minecraft 26.3')
                while True:
                    selected = ask_text('Minecraft version or number', default='1.21.1',
                                        options=('1.21.1', '26.3'))
                    mc = {'1': '1.21.1', '2': '26.3'}.get(selected, selected)
                    if re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,2}(?:\.[0-9]{1,2})?', mc):
                        break
                    problem('choose 1, 2, or write a version such as 1.21.1')
                step = 'plan'
            if step == 'plan':
                # 3. The plan. Nothing here moves or deletes a file.
                say()
                say(Out.bold("Plan"))
                say(f"  write w4ve.toml: Minecraft {mc}, game in {game_dir}/"
                    + (", start command copied from MCDR" if start and not create and mcdr else ""))
                if adopting:
                    say(f"  write down the {len(mods) + len(plugins)} mods and plugins already here")
                if create:
                    say(f"  download the Fabric server launcher for Minecraft {mc} into {LAUNCHER}")
                    say(f"  start it with {memory} GB of memory (--memory changes it)")
                    say(f"  write eula.txt, only if you accept the Minecraft EULA")
                say(Out.dim("  nothing is moved or deleted"))
                if args.dry_run:
                    say(Out.dim("\ndry run, nothing was written"))
                    return 0
                if interactive and (create or adopting) and not ask("Go ahead?", default=True):
                    say("nothing was written")
                    return 0
                step = 'eula'
            if step == 'eula':
                # The EULA is the user's to accept, never ours, so it is asked before a
                # single byte is downloaded: a server that cannot start is not a server.
                if create and not accept_eula:
                    say()
                    say(f"Minecraft needs you to accept its EULA: {EULA_URL}")
                    accept_eula = interactive and ask_eula()
                if create and not accept_eula:
                    problem("not making a server without the EULA accepted "
                            "(--accept-eula says you do)")
                    return 1
                break
        except GoBack:
            previous = {'eula': 'plan', 'plan': 'version' if asked_version else None}.get(step)
            if previous is None:
                raise
            say(Out.dim('  (back)'))
            step = previous
    if create:
        try:
            with task('Finding Fabric for Minecraft ' + mc, 1, 3) as progress:
                url, version = fabric_launcher_url(mc)
                progress.update(100)
        except LookupError as err:
            problem(str(err))
            return 1
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError) as err:
            problem(f"cannot reach Fabric's servers to download the launcher: {err}")
            return 1
        (game / "mods").mkdir(parents=True, exist_ok=True)
        with task('Downloading Fabric for Minecraft ' + mc, 2, 3):
            _, error = download(url, game / LAUNCHER)
        if error:
            problem(f"downloading the Fabric launcher failed: {error}")
            return 1
        (game / "eula.txt").write_text(
            f"# Accepted through `w4ve init` on {time.strftime('%Y-%m-%d')}: {EULA_URL}\n"
            "eula=true\n", encoding="utf-8")
        properties = game / 'server.properties'
        if not properties.exists():
            properties.write_text('# Created by w4ve init; Minecraft fills remaining defaults on first start.\n'
                                  'server-port=25565\nonline-mode=true\n', encoding='utf-8')
        say(f"{Out.sym('ok')} Fabric loader {version} for Minecraft {mc}, in {LAUNCHER}")

    body = TEMPLATE.format(
        name=args.name or root.name,
        kind="client" if args.client else "server",
        mc=mc, java=java_needed(mc), game_dir=game_dir)
    if start:
        # Copied, never rewritten: the flags on it are somebody's tuning, and
        # a start command that is nearly right is a different server.
        body = body.replace(
            '# start = "java -Xms8G -Xmx8G -jar fabric-server-launch.jar nogui"',
            'start    = %s' % json.dumps(start))
    root.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding='utf-8')
    if create:
        progress = Progress('Saving server configuration', 3, 3)
        progress.update(100)
        progress.finish()
    say(f"{Out.sym('ok')} wrote {path}")
    if found:
        say(Out.dim(f"    game_dir = \"{game_dir}\", because {found}"))
    if start and mcdr and not create:
        say(Out.dim("    start command copied from MCDR's config.yml"))
    if adopting:
        cmd_adopt(argparse.Namespace(dir=str(root), dry_run=False), index)

    if getattr(args, "quiet_next", False):
        return 0
    if mcdr:
        say()
        say("MCDR is still the one that starts this server. When you want W4VE to:")
        say(f"  {Out.bold('w4ve migrate mcdr plan')}  every step, and the way back")
        say(Out.dim("  nothing of MCDR is moved; going back is starting MCDR again"))
        Output().card('Server configuration saved; MCDR remains in charge', 'w4ve migrate mcdr plan')
    elif args.client:
        Output().card('Game instance configured', 'w4ve search <text>')
    else:
        remember_server(root)
        Output().card('Server configuration saved', runnable_here(root, 'w4ve run'))
    return 0


def cmd_adopt(args, index):
    """Write down what a server already has, so w4ve can take over from here.

    Every server we run existed long before this tool did. Without this, the
    first thing the CLI says about a real server is 33 lines of "I did not
    install this", which is true and useless.
    """
    server = need_server(args)
    folders = [server.root / install_dir_for({"type": "fabric-mod"}, server),
               server.root / "plugins"]
    found, unknown, unmanageable, updated = [], [], [], 0
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.is_dir() or path.suffix.lower() not in \
                    (".jar", ".mcdr", ".pyz"):
                continue
            meta = read_file_meta(path)
            pid, catalog_version = match_piece(index, meta, path.name)
            # Adopting something the CLI would then refuse to install leaves
            # w4ve.toml asking for a file no command can ever produce.
            if pid and index["pieces"].get(pid, {}).get("type") in NOT_INSTALLABLE:
                unmanageable.append((path.relative_to(server.root), pid))
                continue
            if not pid:
                unknown.append((path.relative_to(server.root), meta))
                continue
            version = catalog_version or (meta or {}).get("version") or "*"
            found.append((pid, version, path))

    for pid, version, path in found:
        say(f"  {Out.ok(pid.ljust(22))} {version:<24} {path.name}")
        if args.dry_run:
            continue
        server.state["pieces"][pid] = {
            "version": version,
            "file": path.name,
            "path": str(path.relative_to(server.root)),
            "sha256": sha256_of(path),
            "source": "adopted",
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        server.set_pin(pid, version)
        updated += 1

    if unmanageable:
        say()
        say(f"{len(unmanageable)} in the catalog but not installable by w4ve:")
        for path, pid in unmanageable:
            say(Out.dim(f"  {path}  ({pid}, "
                        f"{NOT_INSTALLABLE[index['pieces'][pid]['type']]})"))

    if unknown:
        say()
        say(f"{len(unknown)} not in the catalog, left alone:")
        for path, meta in unknown:
            label = (meta or {}).get("id") or "?"
            say(Out.dim(f"  {path}  ({label})"))

    if not args.dry_run:
        server.save_state()
        say()
        say(f"{Out.sym('ok')} adopted {updated} piece{'' if updated == 1 else 's'} into {server.config_path.name}")
    else:
        say(Out.dim("\ndry run, nothing was written"))
    return 0


def cmd_list(args, index):
    pieces = index["pieces"]
    server = Server.find(getattr(args, "dir", None))
    if args.profile:
        profile = index["profiles"].get(args.profile)
        if not profile:
            problem(f"unknown profile '{args.profile}'")
            return 2
        wanted = profile["pieces"]
        pieces = {k: v for k, v in pieces.items() if k in wanted}
    rows = []
    for pid, piece in sorted(pieces.items()):
        if args.type and piece.get("type") != args.type:
            continue
        if args.side and piece.get("side") not in (args.side, "both"):
            continue
        if args.installed and not (server and server.installed(pid)):
            continue
        mark = ""
        if server and server.installed(pid):
            have = server.installed(pid)["version"]
            latest = newest_for(piece, server)
            mark = Out.warn(f"update -> {latest}") \
                if latest and newer(latest, have) else Out.ok("installed")
        rows.append((pid, piece.get("latest") or "-", piece.get("type", ""),
                     piece.get("summary", ""), mark))
    if not rows:
        say("nothing matches")
        return 0
    width = max(len(r[0]) for r in rows)
    for pid, latest, kind, summary, mark in rows:
        line = f"{Out.bold(pid.ljust(width))}  {latest:<12} {kind:<12} {summary[:60]}"
        say(line + (f"  {mark}" if mark else ""))
    say(Out.dim(f"\n{len(rows)} piece{'' if len(rows) == 1 else 's'}"))
    return 0


def cmd_search(args, index):
    needle = args.text.lower()
    hits = []
    for pid, piece in sorted(index["pieces"].items()):
        haystack = " ".join([pid, piece.get("name", ""), piece.get("summary", ""),
                             " ".join(piece.get("tags", []))]).lower()
        if needle in haystack:
            hits.append((pid, piece))
    for pid, piece in hits:
        say(f"{Out.bold(pid)}  {piece.get('latest') or '-'}")
        say(f"    {piece.get('summary', '')}")
    if not hits:
        say(f"nothing matches '{args.text}'")
        Output().then('w4ve search')
        return 0
    Output().then('w4ve install <piece>')
    return 0


def cmd_info(args, index):
    piece = get_piece(index, args.id)
    if not piece:
        return 2
    say(f"{Out.bold(piece.get('name', args.id))}  {piece.get('latest') or '-'}")
    say(f"  {piece.get('summary', '')}")
    say()
    facts = [
        ("id", piece["id"]),
        ("type", f"{piece.get('type')} ({piece.get('side')}-side)"),
        ("status", piece.get("status")),
        ("minecraft", piece.get("mc") or "any"),
        ("origin", piece.get("origin")),
        ("repo", piece.get("repo") and f"https://github.com/{piece['repo']}"),
        ("modrinth", piece.get("modrinth")
         and f"https://modrinth.com/mod/{piece['modrinth']}"),
        ("requires", ", ".join(piece.get("requires", [])) or None),
        ("conflicts", ", ".join(piece.get("conflicts", [])) or None),
        ("installs to", install_dir_for(piece)),
    ]
    for label, value in facts:
        if value:
            say(f"  {label:<12} {value}")
    info = piece.get("modrinth_info") or {}
    if info.get("status") and info["status"] != "approved":
        say(f"  {Out.warn('modrinth')}     {info['status']}, not downloadable there yet")
    releases = piece.get("releases") or []
    if releases:
        say(f"\n  {Out.bold('releases')}")
        for release in releases[:5]:
            files = len(release.get("files", []))
            say(f"    {release['version']:<20} {release.get('source', ''):<9} "
                f"{files} file{'s' if files != 1 else ''}"
                + ("  (prerelease)" if release.get("prerelease") else ""))
    else:
        say(f"\n  {Out.warn('no downloadable release')}")
    return 0


def cmd_profiles(args, index):
    for name, profile in index["profiles"].items():
        say(f"{Out.bold(name)}  {profile.get('name', '')}")
        say(f"  {profile.get('description', '')}")
        say(Out.dim(f"  {len(profile['pieces'])} pieces: "
                    f"{', '.join(profile['pieces'])}"))
        say()
    say(Out.dim("install one with: w4ve install --profile <name>"))
    return 0


def cmd_install(args, index):
    server = need_server(args)
    packages = [t for t in args.ids if t.endswith(".w4ve")]
    if packages:
        if len(packages) != len(args.ids) or args.profile:
            problem("install a .w4ve package on its own, not mixed with catalog ids")
            return 2
        cards = Output.cards
        before = len(JUST_INSTALLED)
        result = install_packages(server, packages, args)
        if not result and Output.cards == cards:  # configure already closed it
            if not args.dry_run and len(JUST_INSTALLED) == before:
                # Every package was already there at that version: saying
                # "Installed" in green next to "already installed" (banco,
                # 20-dic) made the owner wonder which one was true.
                Output().card('Nothing installed: that version is already here',
                              'w4ve install ' + ' '.join(shlex.quote(p) for p in packages)
                              + ' --force')
                return 0
            installation_card(Server(server.root), args)
        return result
    targets = list(args.ids)
    if args.profile:
        profile = index["profiles"].get(args.profile)
        if not profile:
            problem(f"unknown profile '{args.profile}'")
            return 2
        targets += [p for p in profile["pieces"] if p not in targets]
    if not targets:
        problem("nothing to install")
        return 2

    wanted = {}
    for target in targets:
        pid, _, version = target.partition("@")
        wanted[pid] = version or server.pins.get(pid) or None

    conflicts = check_conflicts(index, wanted, server)
    for pid, bad, why in conflicts:
        problem(f"{pid} breaks with the {bad} you have"
                + (f": {why}" if why else ""))
    if conflicts and not args.force:
        say(Out.dim("use --force if you know what you are doing"))
        return 1

    missing = resolve_deps(index, list(wanted), server)
    if missing:
        say(f"also needs: {', '.join(missing)}")
        if args.yes or ask("install them too?", default=True):
            for dep in missing:
                wanted.setdefault(dep, None)

    changed = 0
    installed = []
    skipped = []
    asked = set(targets)
    for number, (pid, version) in enumerate(wanted.items(), 1):
        needed_by = [p for p in asked
                     if pid in ((index["pieces"].get(p) or {}).get("requires") or ())]
        if pid not in asked and needed_by and all(p in skipped for p in needed_by):
            # 20-dic: the companion was skipped and its fabric-api was still
            # installed, with a restart, for nothing.
            say(f"{Out.warn('skip')}  {pid}: only {', '.join(needed_by)} needed it")
            skipped.append(pid)
            continue
        try:
            with task(('Checking ' if args.dry_run else 'Installing ') + pid,
                      number, len(wanted)) as progress:
                did, message = install_one(server, index, pid, version,
                                           args.file if len(wanted) == 1 else None,
                                           dry_run=args.dry_run)
                progress.update(100)
        except SetupFailure as exc:
            problem(str(exc))
            return 1
        if message:
            say(message if did else f"{Out.warn('skip')}  {message}")
            if not did:
                skipped.append(pid)
        changed += bool(did)
        if did:
            installed.append(pid)
    if skipped and not changed and not args.dry_run:
        # 20-dic: "skip ... no downloadable release yet" and then a green
        # "✓ 0 pieces installed or updated" read as success.
        Output().card(f"Nothing was installed: {', '.join(skipped)} could not be "
                      f"(the line{'s' if len(skipped) != 1 else ''} above say{'' if len(skipped) != 1 else 's'} why)",
                      None, kind='bad')
        return 1
    offer_configure(server, installed, args, index)
    result = report_pending(server, changed, args)
    if not result:
        if skipped and not args.dry_run:
            Output().card(f"{changed} installed; not installed: {', '.join(skipped)} "
                          f"(the line{'s' if len(skipped) != 1 else ''} above say{'' if len(skipped) != 1 else 's'} why)",
                          None, kind='bad')
            return 1
        installation_card(Server(server.root), args, changed)
    return result


# Pieces installed or updated by this command, so their services restart once.
JUST_INSTALLED = []


def installation_card(server, args, changed=None):
    if args.dry_run:
        Output().card('Installation plan checked; no files changed', journey_next(server))
        return
    finish_change(server, 'Installed' if changed is None
                  else f"{changed} piece{'s' if changed != 1 else ''} installed or updated",
                  pids=list(JUST_INSTALLED))


def services_of(server, pids):
    """The services the given pieces put in w4ve.toml."""
    out = []
    for pid in pids:
        out.extend((server.state["pieces"].get(pid) or {}).get("services") or [])
    return out


def finish_change(server, done, pids=()):
    """The end of every command that changed what the server runs.

    A running guardian learns about it first (4-nov: a hub installed after
    `w4ve run` did not exist for the guardian), then the one next step of the
    way, or where the players go when nothing is left.
    """
    rt = runtime_module()
    client = rt.Client(server.root) if rt is not None else None
    if client is not None and client.connected():
        reply = reload_guardian(server, client, restart=services_of(server, pids))
        if reply and (reply.get('started') or reply.get('restarted')):
            began = time.monotonic()
            while time.monotonic() - began < 30:
                states = {p['name']: p for p in client.call({'cmd': 'status'}).get('processes', [])}
                if all(states.get(n, {}).get('ready') is not None
                       for n in reply.get('started', []) + reply.get('restarted', [])):
                    break
                time.sleep(1)
    following = journey_next(server, rt=rt)
    if following is None:
        show_all_good(server)
    Output().card(done, following)


def offer_configure(server, pids, args, index):
    """Ask what a piece needs right after installing it, while it is in mind.

    Sending somebody off to remember `w4ve configure <piece>` is how a piece
    ends up installed and never working. Only asked of a person: a script
    gets the same note it always got, and `configure` stays there for later.
    """
    if args.dry_run or args.yes or not sys.stdin.isatty() or settings_module() is None:
        return
    for pid in pids:
        try:
            missing = missing_settings(Server(server.root), pid)
        except Exception:
            continue
        if not missing:
            continue
        say()
        if ask(f"Set up {pid} now? {len(missing)} required answer{'s' if len(missing) != 1 else ''}, "
               "plus optional settings", default=True):
            cmd_configure(argparse.Namespace(
                id=pid, all=False, show=False, set=None, dry_run=False,
                yes=False, dir=str(server.root)), index)
        else:
            say(Out.dim(f"    later: w4ve configure {pid}"))


def cmd_update(args, index):
    server = need_server(args)
    targets = args.ids or list(server.state["pieces"])
    if not targets:
        say("nothing installed yet")
        return 0
    changed = 0
    for pid in targets:
        piece = index["pieces"].get(pid)
        current = server.installed(pid)
        if not piece or not current:
            note(f"{pid} is not installed")
            continue
        release, why = pick_release(piece, None,
                                    server.mc if mc_sensitive(piece) else None)
        if not release:
            note(f"{pid}: {why}")
            continue
        if not newer(release["version"], current["version"]):
            if args.verbose:
                say(Out.dim(f"    {pid} {current['version']} is the newest"))
            continue
        # The newest version of one piece can be the one that breaks another.
        # Carpet TIS 1.82 and Lithium 0.13 is not a hypothetical: it stopped
        # the mirror from booting in August.
        clash = check_conflicts(index, {pid: release["version"]}, server)
        if clash and not args.force:
            for _, other, why in clash:
                note(f"holding {pid} at {current['version']}: "
                     f"{release['version']} breaks with the {other} you have"
                     + (f" ({why})" if why else ""))
            continue
        did, message = install_one(server, index, pid, release["version"],
                                   dry_run=args.dry_run)
        if message:
            say(message)
        changed += bool(did)
    if not changed:
        say("everything is up to date")
    return report_pending(server, changed, args)


def cmd_remove(args, index):
    server = need_server(args)
    removed = 0
    for pid in args.ids:
        entry = server.installed(pid)
        if not entry:
            note(f"{pid} is not installed")
            continue
        if entry.get("source") == "package":
            removed += bool(remove_package(server, pid, args))
            continue
        path = server.root / entry["path"]
        if path.exists():
            if args.dry_run:
                say(f"would delete {entry['path']}")
            else:
                path.unlink()
        if not args.dry_run:
            server.state["pieces"].pop(pid, None)
            server.save_state()
            server.remove_pin(pid)
        say(f"{Out.sym('ok')} removed {pid}")
        removed += 1
    if removed and not args.dry_run:
        # A jar needs a restart; a plugin does not. Saying "mod" for both is
        # how somebody restarts a server full of people for no reason.
        note("anything that was a jar needs a restart to take effect")
    return 0


def cmd_sync(args, index):
    """Make the server match w4ve.toml. Extra pieces are reported, not deleted:
    guessing that a file is garbage and deleting it is how you lose a world."""
    server = need_server(args)
    pins = server.pins
    if not pins:
        say("w4ve.toml has no [pieces], nothing to sync")
        return 0

    changed = 0
    for pid, version in pins.items():
        did, message = install_one(server, index, pid,
                                   None if version in ("*", "latest") else version,
                                   dry_run=args.dry_run)
        if message:
            say(message if did else "    " + message)
        changed += bool(did)

    extra = [pid for pid in server.state["pieces"] if pid not in pins]
    for pid in extra:
        note(f"{pid} is installed but not in w4ve.toml "
             f"(remove it with `w4ve remove {pid}`)")
    if not changed and not extra:
        say(f"{Out.sym('ok')} the server already matches w4ve.toml")
    return report_pending(server, changed, args)


def report_pending(server, changed, args):
    """Offer the restart, never take it.

    Only after something actually changed: a command that installed nothing
    has no business asking to restart a server with people on it.
    """
    if args.dry_run:
        say(Out.dim("dry run, nothing was written"))
        return 0
    pending = server.pending
    if not pending or not changed:
        return 0
    say()
    say(f"{len(pending)} piece{'s' if len(pending) > 1 else ''} "
        f"waiting for a restart: {', '.join(pending)}")
    # If we own the server, restarting it is our job and not a shell command
    # somebody has to remember to write down.
    rt = runtime_module()
    if rt is not None:
        client = rt.Client(server.root)
        if client.connected():
            return restart_with_guardian(server, client, args)

    restart = server.config.get("server", {}).get("restart")
    if not restart:
        say(Out.dim('    Restart with `w4ve run`.'))
        return 0
    if args.yes or ask(f"run `{restart}` now?", default=False):
        result = subprocess.run(restart, shell=True)
        if result.returncode == 0:
            server.clear_pending()
            say(f"{Out.sym('ok')} restarted")
        else:
            problem(f"restart command exited {result.returncode}")
    else:
        say(Out.dim("    it stays pending, `w4ve status` will remind you"))
    return 0


def restart_with_guardian(server, client, args):
    """Stop and start through the guardian, which knows how to wait."""
    if not (args.yes or ask("restart the server now?", default=False)):
        say(Out.dim("    it stays pending, `w4ve status` will remind you"))
        return 0
    stopped = client.call({"cmd": "stop"}, timeout=180)
    if not stopped.get("ok"):
        problem(stopped.get("error") or stopped.get("message"))
        return 1
    say(f"{Out.sym('ok')} {stopped['message']}")
    started = client.call({"cmd": "start"}, timeout=60)
    if not started.get("ok"):
        problem(started.get("error") or started.get("message"))
        return 1
    say(f"{Out.sym('ok')} {started['message']}")
    server.clear_pending()
    say(Out.dim("    `w4ve status` says when it is ready again"))
    return 0


def emit_json(kind, data):
    """One JSON document on stdout, with a schema a script can check.

    The schema name changes when a field changes meaning, never silently:
    a script written against w4ve.status/1 keeps working until it says /2.
    """
    print(json.dumps({"schema": f"w4ve.{kind}/1", "w4ve": VERSION, **data}, indent=2))


def status_json(server, index):
    rt = runtime_module()
    live, processes, plugins = None, [], None
    if rt is not None:
        client = rt.Client(server.root)
        live = client.call({"cmd": "status"}) if client.connected() else None
        state = live if live and live.get("ok") else client.offline_status()
        processes = (state or {}).get("processes") or []
        plugins = (live or {}).get("plugins")
    pieces = []
    for pid in sorted(server.state["pieces"]):
        entry = server.state["pieces"][pid]
        piece = index["pieces"].get(pid, {})
        latest = newest_for(piece, server) if piece else None
        pieces.append({"id": pid, "version": entry["version"],
                       "latest": latest,
                       "update_available": bool(latest and newer(latest, entry["version"])),
                       "pending_restart": bool(entry.get("pending_restart")),
                       "configured": not missing_settings(server, pid)})
    config = server.config.get("server", {})
    emit_json("status", {
        "server": server.root.name, "root": str(server.root),
        "kind": config.get("kind", "server"), "minecraft": server.mc,
        "java": server.java or None, "guardian": bool(live and live.get("ok")),
        "processes": processes, "plugins": plugins, "pieces": pieces,
        "pending_restart": list(server.pending)})
    return 0


def cmd_status(args, index):
    server = need_server(args)
    if getattr(args, "json", False):
        return status_json(server, index)
    config = server.config.get("server", {})
    # "server  server" read like an error (4-nov): the kind only when it is not a server.
    kind = config.get('kind', 'server')
    say(f"{Out.bold(server.root.name)}  Minecraft {server.mc or '?'}  Java {server.java or '?'}"
        + (f"  ({kind})" if kind != 'server' else ''))
    say(Out.dim(f"  {server.config_path}"))
    say()
    show_notes(server.root)
    if recent_notes(server.root):
        say()
    rt = runtime_module()
    if getattr(args, 'wait', False):
        wait_until_settled(server, rt)
    rows = show_status_board(server, rt=rt)
    repair = journey_next(server, rows)
    entries = server.state["pieces"]
    if not entries:
        say()
        say("Nothing installed yet. `w4ve search <text>` finds a piece, "
            "`w4ve install <piece>` adds it.")
        Output().then(repair)
        return 0
    pieces = []
    for pid in sorted(entries):
        entry = entries[pid]
        piece = index["pieces"].get(pid, {})
        latest = newest_for(piece, server) if piece else None
        flag = ""
        if latest and newer(latest, entry["version"]):
            flag = Out.warn(f"update -> {latest}")
        if entry.get("pending_restart"):
            flag = (flag + "  " if flag else "") + Out.warn("waits for restart")
        if missing_settings(server, pid):
            flag = (flag + "  " if flag else "") + Out.warn("not configured")
        pieces.append({'name': pid, 'ok': not flag, 'kind': 'warn' if flag else 'ok',
                       'detail': entry['version'] + ('  ' + plain(flag) if flag else '')})
    say(Out.bold('Installed pieces'))
    Output().table(pieces)
    pending = server.pending
    if pending:
        say()
        say(Out.warn(f"{len(pending)} waiting for a restart"))
    unconfigured = [pid for pid in entries if missing_settings(server, pid)]
    if unconfigured:
        say()
        for pid in unconfigured:
            say(Out.warn(f"`w4ve configure {pid}` before it can run"))
    if repair is None:
        show_all_good(server)
    Output().then(repair)
    return 0


def wait_until_settled(server, rt, limit=300):
    """`status --wait`: come back when nothing is starting any more."""
    if rt is None:
        return
    client = rt.Client(server.root)
    if not client.connected():
        return
    progress = Progress('Waiting for everything to finish starting', 1, 1)
    began = time.monotonic()
    try:
        while time.monotonic() - began < limit:
            reply = client.call({'cmd': 'status'})
            busy = [p['name'] for p in reply.get('processes', [])
                    if not p.get('give_up') and (p.get('state') in ('starting', 'stopping')
                                                 or (p.get('state') == 'running' and p.get('ready') is None))]
            if not busy:
                break
            progress.update(detail=f"{', '.join(busy)}, {int(time.monotonic() - began)} s")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    progress.finish()


def settle_pending(server, game):
    """A piece that waited for a restart stops waiting once Minecraft started after it.

    4-nov: the only thing that cleared the flag was the "restart now?" question
    of `install`; three restarts by hand later, the board still said "waiting
    for restart" and sent the admin to restart again.
    """
    if not game or game.get('state') != 'running' or not game.get('started_at'):
        return
    changed = False
    for entry in server.state['pieces'].values():
        since = entry.get('pending_since')
        if entry.get('pending_restart') and since and game['started_at'] > since:
            entry.pop('pending_restart', None)
            changed = True
    if changed:
        with contextlib.suppress(OSError):
            server.save_state()


def journey_next(server, rows=None, rt=None):
    """The one next step of the admin's way, from what the server really is.

    Every arrow W4VE prints at the end of a command comes from here unless the
    command knows better, so that following arrows always moves forward:
    the first thing that is not ready, in the order it has to be fixed; a
    thing that only needs time gets `status --wait`; nothing at all once
    everything runs (an arrow back to `status` was the 4-nov circle).
    """
    # A move from MCDR has its own steps, and they come first (4-nov, MCDR
    # test: the arrow after the plan said `w4ve run`, skipping the cutover,
    # with MCDR possibly still running the same world).
    phase = migration_state(server.root).get('phase')
    if phase == 'planned':
        return 'w4ve migrate mcdr cutover'
    if rows is None:
        rows = status_board(server, rt=rt if rt is not None else runtime_module())
    def order(row):
        # Answers first (a service without them cannot start anyway), then
        # what has to exist on disk, then what has to run; waiting comes last
        # because something else may be fixed while it finishes.
        name = row['name']
        if row.get('kind') == 'wait':
            return 9
        if name.endswith(' settings'):
            return 0
        if name.endswith(' Python'):
            return 1
        if name == 'Guardian':
            return 2
        if name == 'Minecraft':
            return 3
        if name.endswith(' activation'):
            return 4
        return 5
    for row in sorted((r for r in rows if not r['ok']), key=order):
        return row['repair'] or None
    # 20-dic: "Everything is running" right after changing the address the
    # server mod announces, which it only reads at start [RESTART-NEEDED].
    if server.pending and any(r['name'] == 'Minecraft' and r['ok'] for r in rows):
        return 'w4ve restart'
    if phase == 'cutover':
        return 'w4ve migrate mcdr verify'
    if not server.state['pieces']:
        return 'w4ve search'
    return None


def show_all_good(server):
    """What "nothing left to do" looks like: where the players go."""
    say()
    say(Output().mark('ok', 'Everything is running.'))
    if (server.config.get('server') or {}).get('start'):
        address, port, inside = connection_address(server)
        say(f'  Players connect to {address}:{port}' if not inside else
            f'  Players connect to this machine\'s public address, port {port}'
            ' (the one mapped to this container).')
    if 'wavechat-server' in server.state['pieces']:
        say(Out.dim('  Another server in the same chat: `w4ve community invite <name>` here, '
                    'then `w4ve join` there.'))


def status_board(server, *, rt=None, processes=None, guardian=None):
    """Readiness evidence with a repair command on every failing row."""
    if processes is None:
        live = None
        if rt is not None:
            client = rt.Client(server.root)
            live = client.call({'cmd': 'status'}) if client.connected() else None
        guardian = bool(live and live.get('ok'))
        processes = (live or {}).get('processes', [])
    rows = []
    def row(name, healthy, detail, repair, kind=None):
        rows.append({'name': name, 'ok': bool(healthy), 'detail': detail,
                     'repair': '' if healthy else repair, **({'kind': kind} if kind else {})})
    def waiting(process):
        # "starting" is not broken: it needs time, not a command. Red with a
        # repair under it sent the 4-nov admin to start a server that was starting.
        state = process.get('state')
        return bool(guardian and not process.get('give_up') and (
            state in ('starting', 'stopping') or (state == 'running' and process.get('ready') is None)))
    row('Guardian', guardian, 'running' if guardian else 'stopped', 'w4ve run')
    by_name = {p['name']: p for p in processes}
    settle_pending(server, by_name.get('server'))
    if (server.config.get('server') or {}).get('start'):
        game = by_name.get('server', {})
        ready = game.get('state') == 'running' and game.get('ready') is True
        if not ready and waiting(game):
            row('Minecraft', False, game.get('state'), 'w4ve status --wait', kind='wait')
        else:
            row('Minecraft', ready, game.get('state', 'stopped'), 'w4ve start' if guardian else 'w4ve run')
    for pid in server.state['pieces']:
        missing = missing_settings(server, pid)
        # Only pieces that have settings get a row: "fabric-api settings
        # configured" said nothing (4-nov).
        if missing or (server.state['pieces'][pid] or {}).get('settings'):
            row(pid + ' settings', not missing, 'configured' if not missing else 'missing answers', f'w4ve configure {pid}')
        if (server.state['pieces'][pid]).get('pending_restart'):
            row(pid + ' activation', False, 'waiting for a Minecraft restart', 'w4ve restart' if guardian else 'w4ve run')
    for name, raw in (server.config.get('services') or {}).items():
        process = by_name.get(name, {})
        ready = process.get('state') == 'running' and process.get('ready') is True
        if not ready and waiting(process):
            row(name, False, process.get('state'), 'w4ve status --wait', kind='wait')
            continue
        owner = owner_of(server, 'services', name)
        service, _ = with_answers(server, owner, raw)
        if raw.get('python_requires'):
            command = service.get('command') or []
            interpreter = Path(command[0]) if command else Path('/missing')
            prepared = interpreter.is_file() and (interpreter.parent.parent / 'preparation.json').is_file()
            if not prepared and not ready and owner and server.settings_of(owner).get('python_bin') not in (None, '', 'python3'):
                prepared = python_has_all(command[0], raw.get('python_requires') or [])
            row(name + ' Python', prepared or ready, 'validated' if prepared or ready else 'needs preparation', f'w4ve prepare {name}')
        if owner and missing_settings(server, owner):
            repair = f'w4ve configure {owner}'
        elif not guardian:
            repair = 'w4ve run'
        elif process.get('state') == 'running':
            # Running and failing its health check: `start` only answers
            # "already running" (4-nov). Its log says why.
            repair = f'w4ve logs {name}'
        else:
            repair = f'w4ve start {name}'
        detail = 'ready' if ready else ('running, health check failing' if process.get('state') == 'running'
                                        else process.get('state', 'stopped') + ' / not ready')
        if not ready and process.get('state') == 'running' and str(raw.get('health_url') or '').startswith('http'):
            reason = health_reason(service.get('health_url') or raw['health_url'])
            if reason:
                detail += f': {reason}'
        row(name, ready, detail, repair)
        if raw.get('diagnostic') and server.settings_of(owner).get('capture_game_chat') is True:
            healthy = diagnose_service(server, name, raw, timeout=3) == 'healthy' if ready else False
            row(name + ' chat capture', healthy, 'receiving' if healthy else 'unavailable', 'w4ve source prepare --chat')
    # A server in a community without the WaveChat mod said "green" while its
    # chat reached nobody (4-nov, real test). What stops the community counts.
    with contextlib.suppress(Exception):
        problems, _ = community_health(server, probe=lambda hub: True)
        for problem_text in problems:
            fix = re.findall(r'`(w4ve [^`]+)`', problem_text)
            row('Community', False, problem_text.split(';')[0], fix[0] if fix else '')
    return rows


def health_reason(url):
    """What a failing health URL says about itself, if it says it in JSON."""
    import urllib.request
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            body = response.read(4096)
    except urllib.error.HTTPError as exc:
        body = exc.read(4096)
    except (OSError, ValueError):
        return None
    with contextlib.suppress(ValueError, TypeError, AttributeError):
        problems = json.loads(body).get('problems') or []
        return '; '.join(str(p) for p in problems[:2]) or None
    return None


def show_status_board(server, *, rt=None, processes=None, guardian=None):
    say(Out.bold('Status'))
    rows = status_board(server, rt=rt, processes=processes, guardian=guardian)
    Output().table(rows)
    return rows


# Asked of the interpreter the service will really use. One process, both
# spellings, and no import: a distribution that is installed answers here even
# when its import name is nothing like it.
def python_has_all(interpreter, requirements):
    """Does this interpreter already have every one of these distributions?

    4-nov: an admin (and the GL fixture, offline) pointed `python_bin` at a
    Python that already had the hub's packages, and configure still insisted
    on building an environment and downloading them, which fails offline.
    """
    if not interpreter or not requirements:
        return False
    if "/" in str(interpreter) and not Path(interpreter).exists():
        return False
    for module in requirements:
        name = module.split("[")[0].split("=")[0].split(">")[0].split("<")[0].strip()
        try:
            probe = subprocess.run([str(interpreter), "-c", DISTRIBUTION_PROBE, name, name.replace("_", "-")],
                                   capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return False
        if probe.returncode != 0:
            return False
    return True


DISTRIBUTION_PROBE = """
import importlib.metadata as meta, sys
for name in sys.argv[1:]:
    try:
        meta.distribution(name)
        sys.exit(0)
    except Exception:
        pass
sys.exit(1)
"""


def doctor_report(args, index):
    """`w4ve doctor --report`: doctor, status, config and logs in one file to hand over."""
    import io
    import report
    server = need_server(args)
    if server is None:
        return 2
    quiet = argparse.Namespace(**{**vars(args), "json": True, "report": None, "fix": False})
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        cmd_doctor(quiet, index)
    try:
        found = report.doctor_json(captured.getvalue())
    except ValueError:
        found = {"health": "?", "problems": ["doctor did not finish; its output is not in this report"]}
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        status_json(server, index)
    try:
        status = report.doctor_json(captured.getvalue())
    except ValueError:
        status = {}
    text = report.build(server, VERSION, found, status)
    if args.report == "-":
        sys.stdout.write(text)
        return 0
    path = Path(args.report) if args.report else report.default_path(server)
    if getattr(args, "dry_run", False):
        say(f"would write {path} ({len(text.encode()) // 1024 + 1} KB); nothing written")
        return 0
    try:
        report.write(path, text)
    except OSError as exc:
        problem(f"could not write the report: {exc}")
        return 1
    say(f"{Out.sym('ok')} {path}  ({len(text.encode()) // 1024 + 1} KB)")
    say(Out.dim("  doctor, status, w4ve.toml, Java and the last lines of every log. Secrets, players' IPs"))
    say(Out.dim("  and chat are hidden, and nothing was sent anywhere. Read it, then attach it where you ask for help."))
    return 0


def cmd_doctor(args, index):
    """Everything that is wrong, before the server finds out at 3am."""
    if getattr(args, "report", None) is not None:
        return doctor_report(args, index)
    server = need_server(args)
    problems, warnings = [], []
    entries = server.state["pieces"]
    pins = server.pins

    if not server.mc:
        warnings.append("w4ve.toml does not say which Minecraft version this is, "
                        "so version checks are skipped")

    # 1. what the file says versus what is on disk
    for pid, version in pins.items():
        entry = entries.get(pid)
        if not entry:
            problems.append(f"{pid} is in w4ve.toml but not installed "
                            f"(`w4ve sync`)")
        elif version not in ("*", "latest") and entry["version"] != version:
            problems.append(f"{pid}: w4ve.toml says {version}, "
                            f"installed is {entry['version']}")
    for pid in entries:
        if pid not in pins:
            warnings.append(f"{pid} is installed but not written in w4ve.toml")

    # 2. files that vanished or changed behind our back
    for pid, entry in entries.items():
        for relative, digest, path in entry_files(server, entry):
            if not path.exists():
                problems.append(f"{pid}: {relative} is gone")
            elif relative in (entry.get("editable") or []):
                continue        # a config the operator owns, edits expected
            elif digest and sha256_of(path) != digest:
                warnings.append(f"{pid}: {relative} changed since it was "
                                f"installed (replaced by hand?)")

    # 3. version and side sanity
    seen_pairs = set()
    for pid, entry in entries.items():
        piece = index["pieces"].get(pid)
        if not piece:
            warnings.append(f"{pid} is installed but no longer in the catalog")
            continue
        if (server.mc
                and mc_matches(piece.get("mc"), server.mc,
                               piece.get("mc_exclude", [])) is False
                and not published_for(piece, server.mc)):
            problems.append(f"{pid} supports {piece['mc']}, "
                            f"this server is {server.mc}")
        side = piece.get("side", "both")
        if side != "both" and side != server.kind:
            problems.append(f"{pid} is {side}-side on a {server.kind}")
        for dep in piece.get("requires", []):
            if dep not in entries and index["pieces"].get(dep, {}).get("type") \
                    not in NOT_INSTALLABLE:
                problems.append(f"{pid} needs {dep}, which is not installed")
        for conflict in conflicts_of(piece):
            other = conflict["with"]
            if other not in entries or (other, pid) in seen_pairs:
                continue
            if clashes(conflict, entry["version"], entries[other]["version"]):
                seen_pairs.add((pid, other))
                problems.append(
                    f"{pid} {entry['version']} breaks with {other} "
                    f"{entries[other]['version']}"
                    + (f": {conflict['why']}" if conflict.get("why") else ""))

    # 4. what is actually sitting in mods/, according to the jars themselves
    managed = {path.resolve()
               for entry in entries.values()
               for _, _, path in entry_files(server, entry)}
    mods_dir = server.root / install_dir_for({"type": "fabric-mod"}, server)
    if mods_dir.is_dir():
        by_id, unmanaged = {}, 0
        for jar in sorted(mods_dir.glob("*.jar")):
            meta = read_file_meta(jar) or {}
            by_id.setdefault(meta.get("id") or jar.name, []).append((jar.name, meta))
            if jar.resolve() not in managed:
                unmanaged += 1
            # A mod that declares a Minecraft it does not have is the reason a
            # server boots into "Incompatible mods found" at the worst moment.
            if server.mc and mod_declares_mc(meta.get("mc"), server.mc) is False:
                warnings.append(f"{jar.name} declares Minecraft {meta['mc']}, "
                                f"this server is {server.mc}")
        for mod_id, jars in by_id.items():
            if len(jars) > 1:
                problems.append(f"two jars of '{mod_id}': "
                                f"{', '.join(name for name, _ in jars)}")
        if unmanaged:
            warnings.append(f"{unmanaged} of {sum(len(v) for v in by_id.values())} "
                            f"jars were not installed by w4ve "
                            f"(`w4ve adopt` writes down the ones it knows)")

    # 5. the Java the server actually runs
    if server.java:
        try:
            out = subprocess.run(["java", "-version"], capture_output=True,
                                 text=True, timeout=10)
            found = re.search(r'"(\d+)', out.stderr or out.stdout)
            if found and found.group(1) != server.java:
                warnings.append(f"w4ve.toml says Java {server.java}, "
                                f"`java` on this machine is {found.group(1)}")
        except (OSError, subprocess.SubprocessError):
            warnings.append("no `java` on PATH to check against w4ve.toml")

    # 6. an install that never finished
    pkg = package_module()
    found = pkg.interrupted(server) if pkg else None
    if found:
        problems.append(f"an install of {found['piece']} {found['version']} was "
                        f"interrupted and never rolled back: the next `w4ve "
                        f"install` undoes it, or `w4ve repair` right now")

    # 7. the services a piece brought with it
    rt = runtime_module()
    for service in (rt.services_from(server.config) if rt else []):
        # Expanded first, or every check below is run against the literal
        # `${setting:python_bin}` rather than against the program that will
        # really be started.
        owner = owner_of(server, "services", service["name"])
        service, _answers = with_answers(server, owner, service)
        pending_answers = settings_module().unresolved(service["command"]) \
            if settings_module() else []
        if pending_answers:
            continue        # already reported as "not configured yet"
        where = server.root / service["cwd"]
        if not where.is_dir():
            problems.append(f"service {service['name']}: {service['cwd']} "
                            f"is not there")
            continue
        program = service["command"][0]
        if "/" in program and not Path(program).exists():
            problems.append(f"service {service['name']}: {program} does not exist")
        elif "/" not in program and not shutil.which(program):
            problems.append(f"service {service['name']}: no {program} on PATH")
        # A service that declared what it imports gets checked before it is
        # ever started, which beats reading a traceback at three in the
        # morning.
        entry = (server.config.get("services") or {}).get(service["name"]) or {}
        # Ask the interpreter the service will actually use, not the one
        # running this command: a service pointed at a venv is the normal case.
        interpreter = program if "python" in Path(program).name else sys.executable
        for module in entry.get("python_requires") or []:
            # Asked as a **distribution**, not as an importable module: the pip
            # name and the import name disagree often enough that checking the
            # import reports things as missing that are installed (`pillow` is
            # imported as `PIL`, `python-multipart` as `multipart`).
            name = module.split("[")[0].split("=")[0].split(">")[0].strip()
            probe = subprocess.run([interpreter, "-c", DISTRIBUTION_PROBE,
                                    name, name.replace("_", "-")],
                                   capture_output=True)
            if probe.returncode != 0:
                problems.append(f"service {service['name']} needs the Python "
                                f"package {module}, which is not installed "
                                f"for {Path(interpreter).name}")
    for name, entry in (server.config.get('services') or {}).items():
        if isinstance(entry, dict) and entry.get('diagnostic') is not None:
            outcome = diagnose_service(server, name, entry)
            if outcome not in ('healthy', 'disabled'):
                problems.append(f"service {name}: diagnostic {outcome}; "
                                "run its maintenance diagnostic for details")

    # 8. pieces that were installed and never answered. This is the most
    # common way a piece is "broken": it was never told what it needed.
    module = settings_module()
    for pid in entries:
        for declaration in missing_settings(server, pid):
            problems.append(f"{pid} has no {declaration.name} yet "
                            f"(`w4ve configure {pid}`)")
    if module and module.Secrets(server.root).insecure():
        problems.append("w4ve/secrets.json is readable by other users on this "
                        "machine: chmod 600 it")

    # 9. the disk, which fills up over days and is nobody's job until it is
    for area in storage_areas(server):
        folder = server.root / area["dir"]
        if not folder.is_dir():
            warnings.append(f"storage {area['name']}: {area['dir']} is not there")
            continue
        if not area.get("quota") or not module or not rt:
            continue
        used, _count = rt.folder_usage(folder)
        quota = module.parse_size(area["quota"])
        if quota and used > quota:
            problems.append(f"storage {area['name']} is over its ceiling "
                            f"({module.human_size(used)} of {area['quota']}): "
                            f"`w4ve storage --purge`")
        elif quota and used > quota * 0.9:
            warnings.append(f"storage {area['name']} is nearly full "
                            f"({module.human_size(used)} of {area['quota']})")

    # 10. the public side. 20-dic, clean Ubuntu: doctor said "0 problems"
    # while every picture answered 403, because all it did here was count the
    # routes. Now: can the web server read the folders (local, always), is the
    # address one the pieces can use, and, once a web server config was
    # generated, does each route really answer from outside.
    import fixes
    findings = []
    routes = http_routes(server)
    if routes:
        findings.extend(fixes.check_permissions(server, routes))
        native_wanted = (server.settings_of('wavechat-server') or {}).get('native_chat', True) is not False \
            if 'wavechat-server' in entries else False
        findings.extend(fixes.check_addresses(server, native_wanted))
        if fixes.public_urls(server) and not getattr(args, "offline", False):
            _base, results = fixes.check_routes(server, routes, timeout=4)
            findings.extend(r.finding for r in results if r.finding)
        elif not fixes.public_urls(server):
            warnings.append(f"{len(routes)} public route{'s' if len(routes) != 1 else ''} declared but no "
                            "public address yet, so nobody outside can reach them")
    # One finding per code and fix: twelve 403s are one folder problem.
    unique = {}
    for finding in findings:
        unique.setdefault((finding.code, finding.fix), finding)
    findings = list(unique.values())
    if any(f.code == "HTTP-PERM" for f in findings):
        # The 403s are the same cause said twice; keep the one with the fix.
        findings = [f for f in findings if not (f.code == "HTTP-ROUTE" and "403" in f.detail)]

    # 11. Running as root, which nothing here refuses and everything here
    # should mention. Refusing outright would break every container that runs
    # as root today, which is most of them; saying it is the honest middle,
    # and a mod installed as root is a file the server user cannot replace.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        warnings.append("this is running as root: anything it writes will be "
                        "owned by root, and the server usually is not")

    if server.pending:
        warnings.append(f"waiting for a restart: {', '.join(server.pending)}")

    # 12. being part of a community, which fails quietly when it fails
    community_problems, community_warnings = community_health(server)
    problems.extend(community_problems)
    warnings.extend(community_warnings)

    if (server.config.get('bridge') or {}).get('enabled') is True:
        try:
            import sourceprep
            sourceprep.check(server)
        except (OSError, ValueError, KeyError, ImportError, subprocess.SubprocessError):
            problems.append('Fabric source dependency preflight failed; review `w4ve source prepare --dry-run` before restarting')

    # 13. what the status board shows in red is a problem here too (4-nov:
    # Minecraft had just died on a busy port and doctor said "nothing wrong").
    with contextlib.suppress(Exception):
        rt = runtime_module()
        running = rt is not None and rt.Client(server.root).connected()
        # A server that is off on purpose is not broken; one that should be
        # running and is not, is.
        for row in (status_board(server, rt=rt) if running else []):
            if not row['ok'] and row.get('kind') != 'wait':
                problems.append(f"{row['name']}: {row['detail']}"
                                + (f"; `{row['repair']}`" if row['repair'] else ''))
        port_issue = busy_port(server)
        if port_issue:
            problems.append(port_issue)

    hard = [f for f in findings if f.level == "problem"]
    soft = [f for f in findings if f.level != "problem"]
    total_problems = len(problems) + len(hard)
    total_warnings = len(warnings) + len(soft)
    if getattr(args, "json", False):
        # The manifesto's words for it, the same ones every surface uses.
        health = ("action_required" if total_problems
                  else "attention" if total_warnings else "healthy")
        emit_json("doctor", {"server": server.root.name, "health": health,
                             "problems": problems + [f.text() for f in hard],
                             "warnings": warnings + [f.text() for f in soft],
                             "findings": [f.as_json() for f in findings]})
        return 1 if total_problems else 0
    for line in problems:
        say(f"{Out.bad('problem')}  {line}")
    for finding in hard:
        show_finding(finding)
    for line in warnings:
        say(f"{Out.sym('warn')} {line}")
    for finding in soft:
        show_finding(finding)
    if not total_problems and not total_warnings:
        say(f"{Out.sym('ok')} nothing wrong with {server.root.name}")
    if getattr(args, "fix", False):
        fixable = [f for f in findings if f.apply is not None]
        if not fixable:
            note("nothing here that doctor can fix by itself; the fix lines above say what to do")
        elif args.yes or ask(f"apply {len(fixable)} fix{'es' if len(fixable) != 1 else ''} "
                             f"({', '.join(sorted({f.code for f in fixable}))})?", default=True):
            for finding in fixable:
                try:
                    finding.apply()
                    say(f"{Out.sym('ok')} fixed [{finding.code}]")
                except OSError as exc:
                    problem(f"[{finding.code}] could not be fixed here ({exc}); run: {finding.fix}")
            say(Out.dim("  run `w4ve doctor` again to see what is left"))
    elif any(f.apply is not None for f in findings):
        say(Out.dim("  `w4ve doctor --fix` can apply the fixes marked safe, after asking"))
    # A problem's fix first; a warning's only when there is no problem
    # (4-nov: a missing mod got `w4ve adopt`, the fix of a side warning).
    repairs = [command for line in (problems or warnings)
               for command in re.findall(r'`(w4ve [^`]+)`', line)]
    if not repairs and (hard or soft):
        repairs = ["w4ve doctor --fix"] if any(f.apply for f in findings) else []
    # Never back to `status` (the 4-nov circle): the first repair, or the way on.
    following = repairs[0] if repairs else journey_next(server)
    if following is None and not total_problems and not total_warnings:
        show_all_good(server)
    # Said once (20-dic: the plain summary and this card said it twice).
    Output().card(f"{total_problems} problem{'s' if total_problems != 1 else ''}, "
                  f"{total_warnings} warning{'s' if total_warnings != 1 else ''}",
                  following, kind='bad' if total_problems else 'warn' if total_warnings else 'ok')
    return 1 if total_problems else 0


# ---------------------------------------------------------------------- api

def api_module():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import api
        return api
    except ImportError:
        return None


def cmd_permissions(args, index):
    """Review or explicitly edit member operations of an already paired piece."""
    import sqlite3
    from identity import Authority, IdentityConflict, key
    from pairing import contained
    server = need_server(args)
    if server is None: return 2
    try:
        grants, revokes = set(args.grant or []), set(args.revoke or [])
        if grants & revokes or (args.clear and (grants or revokes)):
            raise ValueError('use separate grant/revoke operations, or clear alone')
        for operation in grants | revokes: key(operation)
        path = contained(server.root, 'w4ve/identity/authority.sqlite3')
        previous = Authority.read_binding_policy(path, args.piece, args.resource, args.subject)
        wanted = [] if args.clear else sorted((set(previous['direct']) | grants) - revokes)
        if len(wanted) > 64: raise ValueError('too many member operations')
        say(f"{args.piece}: {args.resource} / {args.subject}")
        say('  direct now: ' + (', '.join(previous['direct']) or '(none)'))
        say('  direct after: ' + (', '.join(wanted) or '(none)'))
        say('  inherited from *: ' + (', '.join(previous['inherited']) or '(none)'))
        say('  effective after: ' + (', '.join(sorted(set(wanted) | set(previous['inherited']))) or '(none)'))
        if not args.apply or args.dry_run:
            note('preview only; use --apply after reviewing the effective permissions')
            return 0
        if wanted == previous['direct']:
            note('permissions already match; no policy changed')
            return 0
        if not (args.yes or ask('apply these member permissions?', default=False)): return 0
        Authority(path).change_binding_grants(args.piece,args.resource,args.subject,wanted,previous['revision'])
        say('saved  member permissions; existing sessions use the new policy immediately')
        return 0
    except (OSError, ValueError, TypeError, IdentityConflict, sqlite3.Error):
        problem('member policy could not be read or changed; preserve the identity database and review the inputs/current policy')
        return 1


def cmd_api(args, index):
    """The local API: tokens, and asking it things from the command line."""
    module = api_module()
    if module is None:
        problem("this w4ve has no API next to it (api.py is missing)")
        return 2
    server = need_server(args)
    if server is None:
        return 2
    tokens = module.Tokens(server.root)

    if args.action == "token":
        if not args.name:
            problem("give the token a name: w4ve api token dashboard --scope read")
            return 2
        try:
            token = tokens.issue(args.name, args.scope)
        except ValueError as exc:
            problem(str(exc))
            return 1
        say(f"{Out.sym('ok')} {args.name}  ({args.scope})")
        say()
        say(token)
        say()
        # Said once, here, because it is not stored anywhere it can be read
        # back from: what is on disk is the token, and this is the only moment
        # it is on a screen next to its name.
        say(Out.dim("  Copy it now. `w4ve api tokens` lists names, never this."))
        return 0

    if args.action == "tokens":
        listing = tokens.listing()
        if not listing:
            say("no tokens here")
            return 0
        for entry in listing:
            say(f"  {entry['name']:<20} {entry['scope']:<8} "
                f"{Out.dim(entry.get('issued') or '')}")
        if tokens.insecure():
            problem("w4ve/api-tokens.json is readable by other users: chmod 600 it")
            return 1
        return 0

    if args.action == "revoke":
        if not args.name:
            problem("which one? w4ve api revoke dashboard")
            return 2
        gone = tokens.revoke(args.name)
        say(f"{Out.sym('ok')} {gone} revoked" if gone
            else f"{Out.warn('none')}  nothing called {args.name!r}")
        return 0 if gone else 1

    if args.action == "get":
        # Asking the API from here is how somebody checks it works without
        # writing a client first.
        instance = module.Api(server.root)
        path = args.name or "/v1/status"
        if not path.startswith("/"):
            path = "/v1/" + path
        route = ("GET", path.rstrip("/"))
        if route not in module.ROUTES:
            problem(f"no such thing: GET {path}")
            say(Out.dim("  " + ", ".join(sorted(p for m, p in module.ROUTES
                                                if m == "GET"))))
            return 1
        code, payload = instance.run(route, {})
        print(json.dumps(payload, indent=2))
        return 0 if code < 400 else 1

    problem("api takes token, tokens, revoke or get")
    return 2


# ---------------------------------------------------------------------- dev

PLUGIN_TEMPLATE = """# {name}, a W4VE plugin.
# Everything the core needs to know about it lives here.

[plugin]
id       = "{pid}"
name     = "{name}"
version  = "0.1.0"
protocol = 1

[run]
# The interpreter is part of the command on purpose: a plugin with its own
# virtualenv points at that python here and nothing else has to know.
command = ["python3", "main.py"]

[config]
# Whatever is here arrives as `plugin.config`. Edit it, reload the plugin.
greeting = "hello"
"""

PLUGIN_MAIN = '''"""{name}: a W4VE plugin.

Run the conformance kit against this folder before shipping it:

    w4ve dev check .
"""
import sys
from pathlib import Path

# Where the SDK is. Written out by `w4ve dev new` so this file runs from
# anywhere; change it if you move either of them, or install the SDK and
# delete these two lines.
sys.path.insert(0, r"{sdk}")

from w4ve_plugin import Plugin

plugin = Plugin("{pid}", "0.1.0", name="{name}")


@plugin.on_start
def started():
    plugin.log("{pid} is up")


@plugin.command("!!{pid}", help="what this plugin is doing")
def status(source, args):
    """Whatever this returns is shown to whoever ran the command."""
    state = plugin.server_status()
    return [
        "{name} 0.1.0",
        "  server: %s" % ("running" if state.get("running") else "stopped"),
        "  greeting: %r" % plugin.config.get("greeting"),
    ]


@plugin.on("player_joined")
def joined(payload):
    plugin.say("%s, %s" % (plugin.config.get("greeting", "hello"),
                           payload.get("player", "somebody")))


if __name__ == "__main__":
    plugin.run()
'''


def worker_module():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import worker
        return worker
    except ImportError:
        return None


def plugin_env_path(folder):
    """Where a plugin's own virtualenv lives, whether or not it exists."""
    return Path(folder) / ".venv"


def plugin_interpreter(folder):
    """The Python of a plugin's own environment, if it has one."""
    candidate = plugin_env_path(folder) / "bin" / "python"
    return candidate if candidate.exists() else None


def dev_env(args):
    """Build a plugin its own environment, because W4VE will not share hers.

    The manifesto is blunt about this: W4VE does not install a plugin's
    dependencies into its own environment. Two plugins wanting different
    versions of the same library is not a conflict to resolve, it is two
    environments; and a plugin that can add packages to the process watching
    Minecraft is a plugin that can break it from a requirements file.

    ⚠️ **This installs, and it is the only thing here that does.** That is not
    a hole in the rule, it is the shape of it: nothing installs *by itself* or
    as a side effect of starting a server. This is a person typing a command
    about a plugin they chose, being told exactly what will be fetched, and
    saying yes.
    """
    module = worker_module()
    if module is None:
        problem("this w4ve cannot read native plugins (worker.py is missing)")
        return 2
    folder = Path(args.folder or ".").resolve()
    try:
        manifest = module.read_manifest(folder)
    except module.WorkerError as exc:
        problem(str(exc))
        return 1

    wanted = list(manifest.get("requires") or [])
    lock = folder / "requirements.txt"
    if lock.exists():
        # A lockfile wins over the manifest list: it is the one that can carry
        # exact versions and hashes, which is the difference between "install
        # something called requests" and "install this exact file".
        say(Out.dim(f"  using {lock.name}"))
    elif not wanted:
        say(f"{manifest['id']} declares no Python packages, so there is "
            f"nothing to build an environment for")
        return 0

    home = plugin_env_path(folder)
    if home.exists() and not args.force:
        problem(f"{home} already exists (use --force to build it again)")
        return 1

    say(Out.bold(f"{manifest['id']} {manifest['version']}"))
    say(f"  environment: {home}")
    if lock.exists():
        hashed = "--hash=" in lock.read_text(encoding="utf-8")
        say(f"  from: {lock}" + ("  (with hashes)" if hashed
                                 else "  " + Out.warn("(no hashes: a name is "
                                                      "not an identity)")))
    else:
        say(f"  packages: {', '.join(wanted)}")
        say(Out.warn("  no requirements.txt, so these are names and not "
                     "versions: what arrives today may not be what arrives "
                     "tomorrow"))
    say()
    say(Out.dim("  This downloads and runs somebody else's code. A hash "
                "proves identity, never good intentions."))
    if args.dry_run:
        say(Out.dim("dry run, nothing was fetched"))
        return 0
    if not (args.yes or ask("build it?", default=False)):
        say("nothing done")
        return 0

    if home.exists():
        shutil.rmtree(home)
    result = subprocess.run([sys.executable, "-m", "venv", str(home)])
    if result.returncode != 0:
        problem("could not create the environment")
        return 1
    pip = home / "bin" / "pip"
    command = [str(pip), "install"]
    if lock.exists():
        command += ["-r", str(lock)]
        if "--hash=" in lock.read_text(encoding="utf-8"):
            # Refuses anything whose hash is not pinned, including transitive
            # dependencies. Half a locked file is not a locked file.
            command.append("--require-hashes")
    else:
        command += wanted
    result = subprocess.run(command)
    if result.returncode != 0:
        problem("the packages did not install; the environment is left in "
                "place so you can see why")
        return 1

    absent = module.missing_requirements(dict(manifest,
                                              command=[str(home / "bin" / "python")]))
    if absent:
        problem("built it, and it still does not have: " + ", ".join(absent))
        return 1
    say(f"{Out.sym('ok')} {home}")
    say(Out.dim(f"    w4ve dev run {folder}   uses it from now on"))
    return 0


def dev_lock(args):
    """Freeze a plugin's environment into a requirements.txt with hashes.

    What makes an install reproducible is not a list of names, it is a list of
    files. `pip freeze` gives versions; `--hash` is what makes a second machine
    get the same bytes.
    """
    folder = Path(args.folder or ".").resolve()
    interpreter = plugin_interpreter(folder)
    if interpreter is None:
        problem(f"{folder} has no environment yet (w4ve dev env {folder})")
        return 1
    pip = folder / ".venv" / "bin" / "pip"
    result = subprocess.run([str(pip), "freeze"], capture_output=True, text=True)
    if result.returncode != 0:
        problem("could not read the environment")
        return 1
    frozen = [line for line in result.stdout.splitlines() if line.strip()
              and not line.startswith("-e ")]
    if not frozen:
        say("that environment has nothing in it")
        return 0
    lock = folder / "requirements.txt"
    if args.dry_run:
        say(Out.dim(f"would write {len(frozen)} lines to {lock}"))
        return 0
    lock.write_text(
        "# Written by `w4ve dev lock`. Exact versions, so a second machine\n"
        "# gets what this one has.\n"
        "#\n"
        "# ⚠️ Without hashes this pins versions and not files. To pin files:\n"
        "#     pip hash <wheel>   and add --hash= to each line, then\n"
        "#     w4ve dev env . --force   installs with --require-hashes.\n"
        + "\n".join(frozen) + "\n", encoding="utf-8")
    say(f"{Out.sym('ok')} {lock}  ({len(frozen)} package"
        f"{'s' if len(frozen) != 1 else ''})")
    return 0


def cmd_dev(args, index):
    """Everything somebody writing a plugin needs, and nothing else."""
    # One positional for all three: `new` reads it as a name, the others as a
    # folder. Three subcommands with three different nouns would be tidier and
    # would also mean remembering which is which.
    args.folder = args.name or "."
    if args.action == "new":
        return dev_new(args)
    if args.action == "check":
        return dev_check(args)
    if args.action == "run":
        return dev_run(args)
    if args.action == "env":
        return dev_env(args)
    if args.action == "lock":
        return dev_lock(args)
    problem("dev takes new, check, run, env or lock")
    return 2


def dev_new(args):
    """Scaffold a plugin that already passes the conformance kit.

    Starting from something that works beats starting from something that
    merely compiles: the first thing a new plugin author should see is a green
    run, not their own first bug.
    """
    name = args.name or ""
    pid = re.sub(r"[^a-z0-9-]", "-", name.lower()).strip("-")
    if not pid:
        problem("give it a name: w4ve dev new my-plugin")
        return 2
    folder = Path(args.dir or ".") / pid
    if folder.exists():
        problem(f"{folder} already exists")
        return 1
    folder.mkdir(parents=True)
    pretty = name if name != pid else pid.replace("-", " ").title()
    (folder / "w4ve.plugin.toml").write_text(
        PLUGIN_TEMPLATE.format(pid=pid, name=pretty), encoding="utf-8")
    sdk = Path(__file__).resolve().parent / "sdk" / "python"
    (folder / "main.py").write_text(
        PLUGIN_MAIN.format(pid=pid, name=pretty, sdk=sdk), encoding="utf-8")
    say(f"{Out.sym('ok')} {folder}")
    say(Out.dim(f"    w4ve dev check {folder}     does it speak the protocol"))
    say(Out.dim(f"    w4ve dev run {folder}       talk to it by hand"))
    return 0


def dev_check(args):
    """Run the conformance kit. This is what "official SDK" means."""
    kit = Path(__file__).resolve().parent / "sdk" / "conformance.py"
    if not kit.exists():
        problem("the conformance kit is not next to this w4ve")
        return 2
    folder = Path(args.folder or ".").resolve()
    command = [sys.executable, str(kit), str(folder)]
    if args.verbose:
        command.append("--verbose")
    return subprocess.call(command)


def dev_run(args):
    """Start one plugin and talk to it, with no server and no guardian.

    Being able to try a plugin without a Minecraft server is most of what
    writing one involves.
    """
    module = worker_module()
    if module is None:
        problem("this w4ve cannot run native plugins (worker.py is missing)")
        return 2
    folder = Path(args.folder or ".").resolve()
    try:
        manifest = module.read_manifest(folder)
    except module.WorkerError as exc:
        problem(str(exc))
        return 1
    root = Path(tempfile.mkdtemp(prefix="w4ve-dev-"))
    host = module.WorkerHost(root)
    one = module.Worker(manifest, root, host=host)
    host.workers[one.id] = one
    ok, message = one.start()
    say(("%s  %s" % (Out.sym('ok'), message)) if ok
        else ("%s  %s" % (Out.bad("error"), message)))
    if not ok:
        return 1
    say(Out.dim("  commands: " + (", ".join(sorted(one.commands)) or "none")))
    say(Out.dim("  type a command, `!event <name> {json}` to send one, Ctrl-D to leave"))
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            if line.startswith("!event "):
                parts = line.split(None, 2)
                payload = {}
                if len(parts) > 2:
                    try:
                        payload = json.loads(parts[2])
                    except ValueError:
                        payload = {"value": parts[2]}
                one.deliver(parts[1], payload)
                say(Out.dim("  sent"))
                continue
            claimed, lines = host.command(line)
            if not claimed:
                say(Out.warn("  no plugin owns that command"))
            for answer in lines:
                say("  " + str(answer))
    except KeyboardInterrupt:
        pass
    finally:
        one.stop()
    return 0


# ------------------------------------------------------------------ configure

def settings_module():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import piecesettings
        return piecesettings
    except ImportError:
        return None


def discover_module():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import discover
        return discover
    except ImportError:
        return None


def declarations_for(server, pid):
    """What this piece needs told to it, from the state written at install."""
    module = settings_module()
    entry = server.state["pieces"].get(pid) or {}
    if module is None:
        return []
    learn_piece_words(entry)
    return module.declarations_of({"settings": entry.get("settings") or []})


def learn_piece_words(entry):
    """Add a piece's own translations to the catalog the output layer uses."""
    import terminalui
    words = (entry.get("i18n") or {}).get(terminalui.language() or "") or {}
    if words and isinstance(words, dict):
        added = {str(k): str(v) for k, v in words.items() if isinstance(k, str) and isinstance(v, str)}
        if any(terminalui.SPANISH.get(k) != v for k, v in added.items()):
            terminalui.SPANISH.update(added)
            terminalui._TEMPLATES.clear()


def missing_settings(server, pid):
    """Required answers nobody has given yet, in declaration order."""
    values = server.settings_of(pid)
    out = []
    for declaration in declarations_for(server, pid):
        if declaration.when and not values.get(declaration.when):
            continue
        required_link = pid == 'wavechat-server' and values.get('require_link') is True
        link_requirement = required_link and declaration.name in ('native_chat', 'discord_token')
        missing = declaration.name not in values or (link_requirement and not values.get(declaration.name))
        if (declaration.required or link_requirement) and missing:
            out.append(declaration)
    return out


def _prompt(text, default=None):
    """One line of input, or the default when nobody is at the keyboard."""
    if not sys.stdin.isatty():
        return default
    try:
        answer = read_line(Output().prompt(text, default), default=default).strip()
    except EOFError:
        say()
        raise SystemExit(1)
    return answer or default


def _pick(options, title, current=None):
    """Choose from a numbered list of names. Ids never get typed."""
    say()
    say(Out.paint(title, Palette.question))
    say(Out.dim('Choose the number beside the option you want.'))
    for number, (value, label) in enumerate(options, 1):
        mark = "  <- set now" if current and value == current else ""
        say(f"  {number:>2}. {label}{Out.dim(mark)}")
    say()
    while True:
        default_number = next((str(i) for i, (value, _) in enumerate(options, 1) if value == current), '1')
        answer = _prompt("number", default_number)
        if answer is None:
            return current
        try:
            if int(answer) < 1:
                raise ValueError()
            chosen = options[int(answer) - 1]
        except (ValueError, IndexError):
            problem("pick one of the numbers above")
            continue
        return chosen[0]


def secret_input(value):
    if value.startswith('@'):
        path = Path(value[1:]).expanduser()
        try:
            if not path.is_file() or path.stat().st_size > 16384:
                raise OSError()
            return path.read_text(encoding='utf-8').strip()
        except OSError:
            raise settings_module().SettingError('secret file is missing, unreadable or larger than 16 KiB') from None
    if value.startswith('$'):
        name = value[1:]
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name) or not os.environ.get(name):
            raise settings_module().SettingError('secret environment variable is missing or empty')
        return os.environ[name].strip()
    return value


DISCORD_TOKEN = re.compile(r'[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{20,}')
FILE_COMMAND = re.compile(r'(?:sudo\s+)?(?:cat|less|more|head|tail|type|nano|vim?)\s+(\S+)')


def looks_like_file(text):
    """The path inside an answer that is a command or a path, not a secret.

    On 2-nov somebody pasted `cat /opt/.../token.txt` as the bot token: the
    terminal habit of reading a file. Catching it here turns that into "read
    it from that file?" instead of a confusing answer from Discord.
    """
    text = text.strip().strip('"\'')
    match = FILE_COMMAND.fullmatch(text)
    if match:
        return Path(match.group(1).strip('"\'')).expanduser()
    if text.startswith(('/', '~', './', '../')) or re.match(r'[A-Za-z]:[\\/]', text):
        return Path(text).expanduser()
    return None


def configured_answer(declaration, raw):
    value = declaration.coerce(secret_input(raw) if declaration.secret else raw)
    if declaration.name == 'discord_token' and value and not DISCORD_TOKEN.fullmatch(value):
        raise settings_module().SettingError(
            'that does not look like a Discord token: it is three parts joined by dots, '
            'copied from the Bot page of the developer portal (Reset Token)')
    if declaration.name == 'discord_token' and value:
        provider = discover_module()
        if provider is not None:
            try:
                provider.discord_me(value)
            except provider.DiscoveryError as exc:
                raise settings_module().SettingError(str(exc)) from None
    if value and (declaration.name.endswith('_bin') or declaration.data.get('executable')):
        # A program to run: checked now, not when it fails to start (4-nov,
        # real test: "1" was taken as the Python and prepare said "no such file '1'").
        found = shutil.which(str(value)) or (str(value) if os.access(str(value), os.X_OK) and Path(str(value)).is_file() else None)
        if not found:
            raise settings_module().SettingError(
                f'there is no program called {value} here; the usual answer is python3')
    return value


def address_warnings(url, timeout=3.0):
    """What will stop players from reaching a public address, said while it is typed.

    Only warnings: plenty of people answer first and create the DNS record
    after, so nothing here refuses the answer. It never asks a service on the
    internet what this machine's IP is; it only looks the name up.
    """
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ''
    if not host or host == 'localhost' or host.endswith(('.localhost', '.test')):
        return []
    warnings = []
    if parts.scheme == 'http':
        # 20-dic: the old line only said "unencrypted"; what actually happens
        # is that community chat and pairing refuse to start [HTTPS-NEEDED].
        import fixes
        suggestion = fixes.suggested_address()
        warnings.append(f'This address is http: community chat and server pairing only work over https, '
                        f'so they stay off [HTTPS-NEEDED]. Use https://{host} once it has a certificate'
                        + (f', or {suggestion}, which needs no domain.' if suggestion else '.'))
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        found = [literal]
    else:
        result = []
        lookup = threading.Thread(target=lambda: result.append(_lookup(host)), daemon=True)
        lookup.start()
        lookup.join(timeout)
        if not result:
            return warnings + [f'Looking up {host} took more than {timeout:g} s; '
                               'check that this machine can resolve names.']
        found = result[0]
        if not found:
            return warnings + [f'{host} has no DNS record yet. Create an A record for {host} '
                               "pointing at this machine's public IP; players cannot connect "
                               'until it exists. You can keep this address and add the record later.']
    if all(ip.is_private or ip.is_loopback or ip.is_link_local for ip in found):
        warnings.append(f'{host} points at {found[0]}, a private address that players outside '
                        'your network cannot reach. Point it at the public IP of this machine.')
    return warnings


def _lookup(host):
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    return list(dict.fromkeys(ipaddress.ip_address(info[4][0].split('%')[0]) for info in infos))


def feature_requirements(feature, values):
    if feature not in ('music', 'translation'):
        return []
    missing = []
    if feature == 'music' and not shutil.which('ffmpeg'):
        missing.append('ffmpeg')
    module = 'yt_dlp' if feature == 'music' else 'argostranslate'
    python = values.get('python_bin') or 'python3'
    try:
        result = subprocess.run([python, '-c', 'import importlib.util,sys; sys.exit(0 if importlib.util.find_spec(sys.argv[1]) else 1)', module],
                                capture_output=True, timeout=5)
        available = result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        available = False
    if not available:
        missing.append('yt-dlp' if feature == 'music' else 'Argos Translate')
    return missing


def _ask_one(declaration, current, context, server, pid, args, position=''):
    """Ask for one setting, going and looking first when it can."""
    module = settings_module()
    if current is None and not declaration.secret:
        current = declaration.default
    if declaration.name == 'discord_token' and not current:
        # Right before the question it explains, not before an unrelated one
        # (4-nov: it came before "Public address").
        _print_bot_hint(server, pid, [declaration], context)
    say()
    kind = 'required' if declaration.required else 'optional, Enter skips it'
    say(Out.paint(f'{position}{tr(declaration.title)}', Palette.question) + Out.dim(f'  ({tr(kind)})'))
    say(Out.dim(declaration.data.get('prompt_help') or declaration.help))
    if declaration.data.get('example') and declaration.type not in ('bool', 'choice'):
        # 4-nov: "what do I put here?" for the address. An example answers it.
        say(Out.dim(f"  e.g. {declaration.data['example']}"))
    if declaration.name == 'public_url' and current in (None, ''):
        # 20-dic, clean VPS: "what if I have no domain?" was the first human
        # question, and without https community chat stays off. sslip.io gives
        # every IP a name (1-2-3-4.sslip.io) that Caddy can get a certificate
        # for, so a VPS with no domain still gets https with zero setup.
        import fixes
        suggestion = fixes.suggested_address()
        if suggestion:
            say(Out.dim(f"  No domain? {suggestion} already points at this machine and Caddy "
                        "can get its certificate. Enter uses it; type yours to use your own."))
            current = suggestion

    if declaration.discover:
        found = _discovered(declaration, context, server, pid)
        if found is not None:
            if declaration.type == "list":
                return _pick_many(found, "pick the ones that apply", current)
            return _pick(found, "pick one", current)

    if declaration.type == "bool":
        wanted = ask("", default=bool(current if current is not None else declaration.default))
        missing = feature_requirements(declaration.name, context) if wanted and pid == 'wavechat-server' else []
        if missing:
            note('Missing for ' + declaration.name + ': ' + ', '.join(missing))
            if ask('  Keep this feature disabled until these dependencies are installed?', default=True):
                return False
        return wanted
    if declaration.type == "choice":
        return _pick([(o, o) for o in declaration.options], "pick one", current)
    while True:
        shown = 'keep current' if declaration.secret and current else current
        answer = _prompt("", shown)
        if declaration.secret and current and answer == 'keep current':
            return current
        guessed = looks_like_file(answer) if declaration.secret and answer else None
        if guessed is not None:
            note('That looks like a command or a path, not the value itself.')
            if not ask(f'Read it from the file {guessed}?', default=True):
                continue
            answer = '@' + str(guessed)
        if answer is None or (declaration.secret and answer == ""):
            if declaration.required and current is None and sys.stdin.isatty():
                problem('this value is required; enter it to continue')
                continue
            return current if current is not None else declaration.default
        try:
            value = configured_answer(declaration, answer)
        except module.SettingError as exc:
            problem(str(exc))
            continue
        if declaration.type == 'url' and value:
            for warning in address_warnings(value):
                note(warning)
        return value


def _pick_many(options, title, current):
    say()
    say(Out.paint(title, Palette.question))
    say(Out.dim('Use commas between numbers; Enter keeps your selection.'))
    chosen = set(current or [])
    for number, (value, label) in enumerate(options, 1):
        mark = " *" if value in chosen else ""
        say(f"  {number:>2}. {label}{Out.bold(mark)}")
    say()
    default = ','.join(str(i) for i, (value, _) in enumerate(options, 1) if value in chosen)
    while True:
        answer = _prompt("  numbers, separated by commas", default)
        if not answer:
            return list(current or [])
        try:
            numbers = [int(part.strip()) for part in answer.split(',')]
            if any(number < 1 or number > len(options) for number in numbers):
                raise ValueError()
        except ValueError:
            problem('choose numbers from the list; no selection was changed')
            continue
        return list(dict.fromkeys(options[number - 1][0] for number in numbers))


def _discovered(declaration, context, server, pid):
    """Go and ask Discord (or whoever) for the possible answers."""
    module = discover_module()
    if module is None:
        return None
    token_name = module.token_setting_for(declaration.discover)
    token = context.get(token_name) if token_name else None
    try:
        return module.options_for(declaration.discover, token, context)
    except module.DiscoveryError as exc:
        note(f"  {exc}")
        note("  falling back to typing it by hand")
        # What to type, said here (4-nov, real test: "the chat channel" by hand
        # gave no clue whether it wanted a name or a number).
        where = {'discord.guild': ('server', 'the server icon'),
                 'discord.channel': ('channel', 'the channel'),
                 'discord.role': ('role', 'the role in Server Settings → Roles')}.get(declaration.discover)
        if where:
            say(Out.dim(f"  Type its ID: in Discord turn on Settings → Advanced → Developer Mode, "
                        f"then right click {where[1]} → Copy {where[0].title()} ID."))
        return None


def cmd_configure(args, index):
    """Answer what a piece needs, without anybody copying an id by hand.

    This is the command that decides whether a big piece is installable by
    somebody who is not its author. Everything it does is in service of one
    rule: **an id is discovered, never asked for**.
    """
    server = need_server(args)
    if server is None:
        return 2
    module = settings_module()
    if module is None:
        problem("this w4ve cannot handle settings (piecesettings.py is missing)")
        return 2

    pid = args.id
    entry = server.state["pieces"].get(pid)
    if entry is None:
        problem(f"{pid} is not installed here")
        return 1
    declarations = declarations_for(server, pid)
    if not declarations:
        say(f"{pid} has nothing to configure")
        return 0

    values = server.settings_of(pid)
    if args.show:
        return _show_settings(server, pid, declarations, values)

    if args.dry_run and not args.set:
        say(f"would configure {pid}; no settings, grants or pairing files changed")
        return 0

    if args.set:
        result = _set_settings(server, pid, declarations, values, args)
        if result or args.dry_run:
            return result
        # Saved, but a setting another answer made necessary is still empty:
        # say so, or the pairing that never happened looks like it did.
        still = missing_settings(server, pid)
        if still:
            problem("still missing: " + ", ".join(d.name for d in still))
            say(Out.dim(f"  set them with `w4ve configure {pid} --set name=value`; nothing was paired yet"))
            return 1
        paired = _configure_pairing(server, pid, entry)
        result = paired or prepare_configured_piece(Server(server.root), pid, args)
        if not result:
            finish_change(Server(server.root), f'{pid} settings saved', pids=[pid])
        return result

    asked = 0
    returning = any(d.required and d.name in values for d in declarations)
    ordered = sorted(declarations, key=lambda d: 0 if d.required and not d.when else 1)

    def will_ask(d, offered=False):
        """The same skips as the loop below, to say "question 3 of 7"."""
        if d.when and not values.get(d.when):
            return False
        if overridden(d):
            return False
        if not d.required and not args.all and not (offered or optional_block):
            return False
        known = d.name in values and not (
            pid == 'wavechat-server' and values.get('require_link') is True
            and d.name in ('native_chat', 'discord_token') and not values.get(d.name))
        if known and not args.all:
            return False
        if returning and not args.all and not d.required and not d.when:
            return False
        return d.required or args.all or sys.stdin.isatty()

    def overridden(d):
        """An "unless" setting that is on makes this one moot (and off)."""
        other = d.data.get('unless')
        if not other:
            return False
        twin = next((x for x in declarations if x.name == other), None)
        return bool(values.get(other, twin.default if twin is not None else None))

    for d in declarations:
        if overridden(d) and values.get(d.name):
            note(f"{d.title} is off: {next((x.title for x in declarations if x.name == d.data['unless']), d.data['unless'])} "
                 "already does it, and both together send every message twice")
            values[d.name] = False

    optional_block = None
    # (position, setting, value before) of each question answered, so Esc can
    # go back to it (asked for on 4-nov). A while, not a for: going back jumps.
    history = []
    number = -1
    while number + 1 < len(ordered):
        number += 1
        declaration = ordered[number]
        if declaration.when and not values.get(declaration.when):
            continue
        if overridden(declaration):
            continue
        known = declaration.name in values
        required_for_link = pid == 'wavechat-server' and values.get('require_link') is True and declaration.name in ('native_chat', 'discord_token')
        if required_for_link and not values.get(declaration.name):
            known = False
        invalid_token = False
        if declaration.name == 'discord_token' and values.get(declaration.name):
            try:
                configured_answer(declaration, values[declaration.name])
            except module.SettingError as exc:
                problem(str(exc))
                if not sys.stdin.isatty():
                    return 1
                values.pop(declaration.name, None)
                known = False
                invalid_token = True
        if known and not args.all:
            continue
        if returning and not args.all and not declaration.required and not declaration.when and not invalid_token and not required_for_link:
            continue
        if not declaration.required and not args.all and not sys.stdin.isatty():
            continue
        if not declaration.required and not required_for_link and not invalid_token and not args.all:
            # Twelve questions in a row wore the 2-nov admin out before the one
            # that mattered. The required ones come first; the rest have
            # defaults that work, so they are offered once, as a block.
            if optional_block is None:
                rest = [d for d in ordered[number:] if not d.required and will_ask(d, offered=True)]
                if not rest:
                    optional_block = False
                    continue
                say()
                say(Out.bold(f"{len(rest)} optional setting{'s' if len(rest) != 1 else ''} "
                             "already have defaults that work") + Out.dim(":"))
                # A few names, not all thirteen run together (4-nov).
                names = [d.title for d in rest]
                shown = ', '.join(names[:4]) + (f' and {len(names) - 4} more' if len(names) > 4 else '')
                say(Out.dim('  ' + shown))
                try:
                    optional_block = ask("Go through the optional ones now?", default=False)
                except GoBack:
                    if not history:
                        raise
                    number, name, before = history.pop()
                    values.pop(name, None) if before is None else values.__setitem__(name, before)
                    asked -= 1
                    optional_block = None
                    number -= 1
                    say(Out.dim('  (back)'))
                    continue
                if not optional_block:
                    say(Out.dim(f"    later: w4ve configure {pid} --all"))
            if not optional_block:
                continue
        # Recounted each time: an answer can open questions that depend on it.
        total = asked + 1 + sum(1 for later in ordered[number + 1:] if will_ask(later))
        try:
            answer = _ask_one(declaration, values.get(declaration.name), values,
                              server, pid, args, position=f'[{asked + 1}/{total}] ')
        except GoBack:
            if not history:
                raise  # the first question: out, nothing more changed
            number, name, before = history.pop()
            values.pop(name, None) if before is None else values.__setitem__(name, before)
            asked -= 1
            number -= 1
            say(Out.dim('  (back)'))
            continue
        if answer is None:
            continue
        history.append((number, declaration.name, None if values.get(declaration.name) is None
                        else values.get(declaration.name)))
        values[declaration.name] = answer
        asked += 1
        if declaration.secret:
            server.set_setting(pid, declaration.name, answer, declarations, pid)
        if declaration.name == "discord_token" and answer:
            _print_invite(answer)
        # Written after each answer, not at the end: a session interrupted
        # halfway keeps what was already answered instead of starting over.
        server.write_settings(pid, {k: v for k, v in values.items()
                                    if k not in {d.name for d in declarations
                                                 if d.secret}},
                              declarations, pid)

    say()
    if asked:
        say(f"{Out.ok('saved')}  {pid}: {asked} answered")
    still = missing_settings(server, pid)
    if still:
        problem("still missing: " + ", ".join(d.name for d in still))
        say(Out.dim(f"  run `w4ve configure {pid}` again when you have them"))
        return 1
    say(Out.dim(f"  values in w4ve.toml under [settings.{pid}]"))
    if any(d.secret for d in declarations):
        say(Out.dim("  secrets in w4ve/secrets.json (mode 600)"))
    paired = _configure_pairing(server, pid, entry)
    if paired:
        return paired
    prepared = prepare_configured_piece(Server(server.root), pid, args)
    if prepared:
        return prepared
    setup_next_step(Server(server.root), pid, entry)
    return 0


def prepare_configured_piece(server, pid, args):
    """Complete the local setup authorized by the selected settings."""
    if getattr(args, 'dry_run', False):
        return 0
    import serviceprep
    pending = []
    for name, raw in (server.config.get('services') or {}).items():
        if not raw.get('python_requires') or owner_of(server, 'services', name) != pid:
            continue
        try:
            planned = serviceprep.plan(server, name)
            service, _ = with_answers(server, pid, raw)
            interpreter = Path(service['command'][0])
            metadata = interpreter.parent.parent / 'preparation.json'
            previous = json.loads(metadata.read_text()) if metadata.is_file() else {}
            if interpreter.is_file() and all(previous.get(key) == planned[key] for key in ('requirements', 'extras')):
                continue
            chosen = server.settings_of(pid).get('python_bin')
            if chosen and chosen != 'python3' and python_has_all(service['command'][0], planned['requirements']):
                continue  # the admin's own Python already has it all
        except (OSError, ValueError, KeyError):
            previous = {}
        pending.append(name)
    if pending:
        say()
        for name in pending:
            say(f'{name} needs its own Python environment: a few packages, about a minute.')
        if not (getattr(args, 'yes', False) or ask('Prepare it now?' if len(pending) == 1
                                                   else 'Prepare them now?', default=True)):
            say(Out.dim('    later: ' + ', '.join(f'`w4ve prepare {n}`' for n in pending)))
            return 0
        for name in pending:
            result = cmd_prepare(argparse.Namespace(service=name, dir=str(server.root), python=None,
                include=[], wheelhouse=None, no_index=False, dry_run=False, yes=True, nested=True), None)
            if result:
                return result
        server = Server(server.root)
    values = server.settings_of(pid)
    if pid == 'wavechat-server':
        options = {key: values[key] for key in ('require_link', 'link_discord_url') if key in values}
        if options:
            from pairing import contained
            changed = _companion_settings(contained(server.root / server.game_dir, COMPANION_CONFIG), options=options)
            if changed and pid in server.state['pieces']:
                server.state['pieces'][pid]['pending_restart'] = True
                server.save_state()
    if values.get('capture_game_chat') is True:
        say('Preparing public chat capture: w4ve source prepare --chat --yes')
        result = cmd_source(argparse.Namespace(action='prepare', dir=str(server.root),
            bridge_file=None, fabric_api=None, chat=True, retention=None, java=None,
            dry_run=False, yes=True), None)
        if result:
            problem('chat capture is not ready; repair with `w4ve source prepare --chat`')
            return result
        if pid == 'wavechat-server':
            from pairing import contained
            _companion_settings(contained(server.root / server.game_dir, COMPANION_CONFIG),
                                options={'native_capture_channel': ''})
            entry = server.state['pieces'].setdefault(pid, {})
            entry['capture_owner'] = 'bridge'
            entry['pending_restart'] = True
            server.save_state()
    elif pid == 'wavechat-server' and server.state['pieces'].get(pid, {}).get('capture_owner') == 'bridge':
        from pairing import contained
        import sourceprep
        if (server.config.get('bridge') or {}).get('enabled') is True:
            sourceprep.configure_source(server, False, (server.config.get('bridge') or {}).get('retention', 300))
        _companion_settings(contained(server.root / server.game_dir, COMPANION_CONFIG),
                            options={'native_capture_channel': 'general'})
        server.state['pieces'][pid].pop('capture_owner')
        server.state['pieces'][pid]['pending_restart'] = True
        server.save_state()
    return 0


def setup_next_step(server, pid, entry):
    entry = server.state['pieces'].get(pid) or entry
    if pid != 'wavechat-server':
        for line in entry.get('guide') or []:
            say('  ' + line)
        finish_change(server, f'{pid} configured', pids=[pid])
        return
    from pairing import contained
    import sourceprep
    game = server.root / server.game_dir
    existing = [p for p in (game / 'mods').glob('*.jar') if (read_file_meta(p) or {}).get('id') == 'wavechat']
    if not existing:
        for path in sorted((server.root / 'w4ve/client').glob('wavechat-*.jar')):
            try:
                selected = sourceprep.artifact(path, 'wavechat', server.mc)
                with zipfile.ZipFile(path) as jar:
                    jar.getinfo('xyz/w4ve/wavemotes/server/IdentityBinding.class')
                destination = contained(game, 'mods/' + path.name)
                sourceprep.atomic_write(destination, path.read_bytes(), 0o644, replace=False)
                entry.setdefault('files', {})['mods/' + path.name] = selected['sha256']
                entry['pending_restart'] = True
                server.state['pieces'][pid] = entry
                server.save_state()
                say('Prepared the matching WaveChat server jar from the installed package.')
                existing = [destination]
                break
            except (ValueError, OSError, KeyError, zipfile.BadZipFile):
                continue
    routes = http_routes(server)
    if routes:
        output = contained(server.root, 'w4ve/generated/wavechat-nginx.conf')
        if not output.exists():
            sourceprep.atomic_write(output, (render_nginx(server, routes) + '\n').encode(), 0o644, replace=False)
        say(f'Prepared the web-server snippet: {output}')
    if not existing:
        say(f'Next: add the WaveChat jar for Minecraft {server.mc} to {game / "mods"}; this package did not contain a compatible server jar.')
        Output().card('Hub configuration saved; the server jar is still needed', None)
    else:
        finish_change(server, 'WaveChat configured', pids=[pid])


def _configure_pairing(server, pid, entry):
    if entry.get("pairing") is None:
        return 0
    from pairing import configure
    try:
        result = configure(server, pid, entry["pairing"], server.settings_of(pid))
    except (ValueError, OSError) as exc:
        if "HTTPS" in str(exc):
            # 20-dic: "pairing requires a public HTTPS address without
            # credentials/query/fragment" told a person nothing they could do.
            import fixes
            settings = server.settings_of(pid) or {}
            finding = fixes.Finding(
                "HTTPS-NEEDED",
                f"community chat and pairing need an https:// address; {settings.get('public_url') or 'this one'} "
                "is not, so they stay off (everything else still works)",
                fix=f"w4ve configure {pid} --set public_url=https://... (a free name like "
                    f"{fixes.suggested_address() or 'https://1-2-3-4.sslip.io'} works), or w4ve configure {pid} "
                    "--set native_chat=no")
            show_finding(finding)
            _tell_companion(server, pid, f"{finding.text()}; fix: {finding.fix}")
            _retire_pairing(server, pid, entry)
            return 1
        problem(f"{pid} pairing is not ready: {exc}")
        return 1
    # Paired, or community chat turned off on purpose: nothing for the ops to hear.
    _tell_companion(server, pid, "")
    if not result["enabled"]:
        _retire_pairing(server, pid, entry)
    if result["enabled"]:
        # 4-nov: "paired this Minecraft instance and the local service" and
        # "restart the companion" meant nothing to a new admin.
        say(f"{Out.sym('ok')} The {pid} mod on this server and its service are linked; "
            "it takes effect the next time Minecraft starts.")
        if result.get("changed") and pid in server.state["pieces"]:
            # Remembered, not only said: status and doctor keep reminding, and
            # the next `w4ve run`/`restart` clears it [RESTART-NEEDED].
            server.state["pieces"][pid]["pending_restart"] = True
            server.save_state()
        named = _current_server_name(server, result)
        if named in GENERIC_SERVER_NAMES:
            # 4-nov, real test: Discord showed "alice [server]" because the
            # default folder is ~/server. 26-nov: asked here, with the folder
            # as the default, instead of only saying how to change it later.
            named = _ask_server_name(server, result, named)
        if named in GENERIC_SERVER_NAMES:
            say(Out.dim(f"  In the shared chat this server shows as [{named}]. "
                        f"A name players recognise: `w4ve community label {named} <name>`"))
    return 0


def _retire_pairing(server, pid, entry):
    """Community chat cannot be on: the server mod must stop using its old pairing."""
    from pairing import deactivate
    try:
        removed = deactivate(server, pid, entry["pairing"])
    except (OSError, ValueError, KeyError):
        return
    if not removed:
        return
    say(Out.dim(f"  The {pid} mod's old pairing was taken away, so it stops relaying; "
                "pairing again later keeps the same identity."))
    if pid in server.state["pieces"]:
        server.state["pieces"][pid]["pending_restart"] = True
        server.save_state()


def _tell_companion(server, pid, problem_text):
    """Leave the server mod the reason community chat is off, or clear it.

    20-dic: with an http address W4VE pairs nothing, so the mod had no hub to
    ask and the ops got a plain chat with no reason. The mod reads
    `w4ve_problem` at start and tells ops on joining, with the fix and a link.
    An empty reason is only written over one that is there: a server that never
    had a problem keeps its file as it was.
    """
    if pid != 'wavechat-server':
        return
    from pairing import contained
    try:
        path = contained(server.root / server.game_dir, COMPANION_CONFIG)
        if not problem_text and (not path.exists() or '"w4ve_problem"' not in path.read_text(encoding="utf-8")):
            return
        _companion_settings(path, options={"w4ve_problem": problem_text})
    except (OSError, ValueError):
        pass  # a missing in-game hint never stops configure


# Folder names that say nothing in a chat line shared by several servers.
GENERIC_SERVER_NAMES = ('server', 'servers', 'minecraft', 'mc', 'srv', 'servidor', 'game')


def _authority(server):
    from identity import Authority
    return Authority(Path(server.root) / "w4ve/identity/authority.sqlite3")


def _current_server_name(server, paired):
    """The name the community knows this server by (pairing set it from the folder)."""
    from pairing import default_server_name
    try:
        rows = _authority(server).community_servers(paired["community"])["servers"]
        return next(row["name"] for row in rows if row["instance"] == paired["instance"])
    except (StopIteration, KeyError, ValueError, OSError):
        return default_server_name(server.root)


def _ask_server_name(server, paired, current):
    """Ask what players call this server; Enter (or no terminal) keeps `current`."""
    from identity import server_name, NameTaken
    if not sys.stdin.isatty():
        return current
    say()
    while True:
        try:
            answer = read_line(Output().prompt(
                f"What do players call this server? It shows as [{current}] in the shared chat and in Discord",
                current, f"Lowercase letters, digits, - or _ (up to 24). Enter keeps {current}."),
                default=current).strip().lower()
        except (EOFError, GoBack):
            say()
            return current
        if not answer or answer == current:
            return current
        try:
            server_name(answer)
        except ValueError as exc:
            problem(str(exc))
            continue
        try:
            _authority(server).name_instance(paired["community"], paired["instance"], answer)
        except NameTaken:
            problem(f"another server of the community is already called {answer}; choose another name")
            continue
        say(f"{Out.sym('ok')} " + tr(f"In the shared chat this server shows as [{answer}]."))
        return answer


def _print_bot_hint(server, pid, declarations, values):
    """If a piece needs a Discord token, say exactly how to get one."""
    if not any(d.name == "discord_token" for d in declarations):
        return
    if values.get("discord_token"):
        return
    say()
    say(Out.bold("Getting the Discord token (two minutes, once)"))
    say("  1. https://discord.com/developers/applications  ->  New Application")
    say("  2. Bot tab  ->  Reset Token  ->  copy it")
    say("  3. Bot tab  ->  Message Content Intent  ->  ON")
    say(Out.dim("     (without that last one the bridge sees empty messages)"))
    say("  4. paste it here when asked")
    module = discover_module()
    if module:
        say(Out.dim("     w4ve will print the invite link with the right "
                    "permissions once it has the token"))


def _print_invite(token):
    """Say who the token belongs to, and hand over the invite link.

    Two things at once on purpose: the first call also proves the token works,
    so a typo is caught here rather than when the service refuses to start.
    """
    module = discover_module()
    if module is None:
        return
    try:
        me = module.discord_me(token)
    except module.DiscoveryError as exc:
        problem(str(exc))
        return
    say(f"  {Out.ok('token ok')}  the bot is {me.get('username', '?')}")
    try:
        guilds = module.discord_guilds(token)
    except module.DiscoveryError:
        guilds = []
    if not guilds:
        say()
        say("  It is not in any Discord server yet. Invite it with this link, "
            "then keep going:")
        say(f"  {module.invite_url(me.get('id'))}")
        _prompt("  press enter when it is in", "")


def _show_settings(server, pid, declarations, values):
    say(Out.bold(f"settings for {pid}"))
    for declaration in declarations:
        name = declaration.name
        if declaration.secret:
            shown = Out.ok("set") if values.get(name) else Out.warn("not set")
        elif name in values:
            shown = json.dumps(values[name])
        else:
            shown = Out.warn("not set") if declaration.required else Out.dim("default")
        say(f"  {name:<20} {shown}")
        say(Out.dim('    ' + declaration.help))
    return 0


def _set_settings(server, pid, declarations, values, args):
    """`--set name=value`, for scripts and for anybody who hates prompts."""
    module = settings_module()
    changed = 0
    for pair in args.set:
        if "=" not in pair:
            problem(f"{pair!r} is not name=value")
            return 2
        name, raw = pair.split("=", 1)
        name = name.strip()
        declaration = next((d for d in declarations if d.name == name), None)
        if declaration is None:
            problem(f"{pid} has no setting called {name!r}")
            return 1
        try:
            value = configured_answer(declaration, raw)
            missing = feature_requirements(name, values) if value is True and pid == 'wavechat-server' else []
            if missing:
                raise module.SettingError('cannot enable ' + name + '; install ' + ', '.join(missing) + ' first, or --set ' + name + '=false')
        except module.SettingError as exc:
            problem(f"{name}: {exc}")
            return 1
        if args.dry_run:
            say(f"would set {name}")
            continue
        server.set_setting(pid, name, value, declarations, pid)
        if not declaration.secret:
            values[name] = value
        changed += 1
    if changed and not args.dry_run:
        server.write_settings(pid, {k: v for k, v in values.items()
                                    if k not in {d.name for d in declarations
                                                 if d.secret}},
                              declarations, pid)
        say(f"{Out.ok('saved')}  {changed} changed")
    return 0


# ----------------------------------------------------------------------- http

CACHE_HEADERS = {
    "immutable": 'add_header Cache-Control "public, max-age=604800, immutable";',
    "short": 'add_header Cache-Control "public, max-age=60";',
    "none": 'add_header Cache-Control "no-store";',
}


def http_routes(server):
    """`[http.<name>]` blocks, longest path first.

    Sorted here rather than left to the operator because nginx picks the
    longest matching prefix but an exact `location =` beats every prefix, and
    getting that order wrong is what made `/v1/upload` get eaten by `/v1` on a
    real machine.
    """
    out = []
    for name, entry in (server.config.get("http") or {}).items():
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        out.append({
            "name": name,
            "path": entry["path"],
            "serve": entry.get("serve"),
            "proxy": entry.get("proxy"),
            "cache": entry.get("cache", "none"),
            "max_body": entry.get("max_body"),
            "exact": bool(entry.get("exact")),
            "why": entry.get("why", ""),
        })
    return sorted(out, key=lambda r: (not r["exact"], -len(r["path"])))


def render_nginx(server, routes):
    """A block to paste into an nginx server, or to include from one.

    Generated rather than documented: the four things that go wrong here (the
    order, the body size, the cache header, the trailing slash of an alias) are
    all things a program can get right every time and a person gets right most
    times.
    """
    root = Path(server.root).resolve()
    lines = [
        "# Generated by w4ve. Paste inside the `server { }` that serves your",
        "# public domain, or save it and `include` it from there.",
        "#",
        "# The order matters: exact matches (`location =`) first, then the",
        "# longest prefixes. w4ve already sorted them for you.",
        "",
    ]
    for route in routes:
        if route["why"]:
            lines.append(f"# {route['why']}")
        marker = "= " if route["exact"] else ""
        lines.append(f"location {marker}{route['path']} {{")
        if route["max_body"]:
            lines.append(f"    client_max_body_size {route['max_body']};")
        if route["serve"]:
            folder = (root / route["serve"]).as_posix().rstrip("/") + "/"
            quoted = '"' + folder.replace('\\','\\\\').replace('"','\\"').replace('$','\\$') + '"'
            lines.append(f"    alias {quoted};")
            lines.append("    autoindex off;")
            # Its own header, always: without it this location inherits
            # whatever the parent one says, and a Content-Disposition from a
            # neighbour turns every image into a download.
            lines.append(f"    {CACHE_HEADERS.get(route['cache'], CACHE_HEADERS['none'])}")
        else:
            lines.append(f"    proxy_pass http://{route['proxy']}{route['path']};")
            lines.append("    proxy_set_header Host $host;")
            lines.append("    proxy_set_header X-Forwarded-For $remote_addr;")
            lines.append("    proxy_read_timeout 120s;")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def render_caddy(server, routes):
    """The same thing for Caddy, which is what a first timer should be using.

    Caddy gets its own renderer and not a footnote because it does the part
    that stops people cold (a certificate) by itself.
    """
    root = Path(server.root).resolve()
    # 20-dic, clean Ubuntu: "put this under the site block for your domain"
    # was one more thing to get wrong, and w4ve already knows the domain. With
    # an https public address the whole site block comes out, ready to be the
    # Caddyfile; without one, the inside of it, as before.
    import fixes
    host = next((urllib.parse.urlsplit(u).hostname for u in fixes.public_urls(server)
                 if u.startswith("https://") and urllib.parse.urlsplit(u).hostname), None)
    indent = "\t" if host else ""  # tabs: what `caddy fmt` writes, so Caddy does not warn "not formatted"
    if host:
        lines = ["# Generated by w4ve: a whole Caddyfile for this server's public address.",
                 "# Save it as /etc/caddy/Caddyfile (or add it to yours) and reload Caddy.",
                 "# Caddy gets the certificate by itself once the name points at this",
                 "# machine and ports 80 and 443 are open.",
                 "", f"{host} {{"]
    else:
        lines = ["# Generated by w4ve. Put this in your Caddyfile, inside the site",
                 "# block for your domain. Caddy gets the certificate by itself.",
                 "# (Set an https public address and `w4ve http caddy` writes the whole block.)",
                 ""]
    for route in routes:
        block = []
        if route["why"]:
            block.append(f"# {route['why']}")
        matcher = route["path"]
        if route["serve"]:
            folder = (root / route["serve"]).as_posix()
            block.append(f"handle_path {matcher.rstrip('/')}/* {{")
            block.append(f"\troot * {json.dumps(folder,ensure_ascii=False)}")
            cache = {'immutable': 'public, max-age=604800, immutable', 'short': 'public, max-age=60'}.get(route['cache'],'no-store')
            block.append(f'\theader Cache-Control "{cache}"')
            block.append("\tfile_server")
            block.append("}")
        else:
            block.append(f"handle {matcher if route['exact'] else matcher + '*'} {{")
            if route["max_body"]:
                # One line (`request_body { max_size 8m }`) is not valid
                # Caddyfile: Caddy 2.6 stops at "Unexpected next token after
                # '{' on same line" (20-dic, clean Ubuntu 24.04).
                block.append("\trequest_body {")
                block.append(f"\t\tmax_size {route['max_body']}")
                block.append("\t}")
            block.append(f"\treverse_proxy {route['proxy']}")
            block.append("}")
        lines.extend(indent + line if line else line for line in block)
        lines.append("")
    if host:
        # Anything else: a plain 404, not Caddy's empty 200, which made a
        # path-traversal probe look like it worked (20-dic; nothing leaked).
        lines.append("\thandle {")
        lines.append('\t\trespond "Not here" 404')
        lines.append("\t}")
        lines.append("}")
    return "\n".join(lines)


PROBE_REASONS = {
    "https_json_verified": "answers, and it is what was expected",
    "https_status_verified": "answers with the expected status",
    "invalid_https_endpoint": "this is not an https:// address without user, query or fragment",
    "invalid_json": "answers, but not with JSON (is this the right path, like /hello?)",
    "unexpected_status": "answers with a different status than expected",
    "endpoint_not_ready": "answers that it is not ready",
    "software_mismatch": "answers, but it is a different program",
    "capability_unavailable": "answers, but that capability is off",
    "certificate_verification_failed": "its certificate cannot be checked",
    "tls_failed": "the secure connection failed",
    "dns_failed": "that name does not resolve",
    "timeout": "it did not answer in time",
    "endpoint_unavailable": "nothing answers there",
    "response_too_large": "the answer is too large to be a status",
}


def show_finding(finding, output=None):
    """One known condition: the code and what is wrong, the fix, where to read more."""
    output = output or Output()
    kind = 'bad' if finding.level == 'problem' else 'warn'
    output.write(output.mark(kind, finding.text()))
    if finding.fix:
        output.write(Out.dim("    fix: ") + finding.fix)
    output.write(Out.dim(f"    why: {finding.more}"))


def http_check_all(args):
    """`w4ve http check`: every public route, asked the way a player's game asks."""
    import fixes
    server = need_server(args)
    if server is None:
        return 2
    routes = http_routes(server)
    if not routes:
        say("no piece here asks for anything on the public side")
        return 0
    findings = fixes.check_permissions(server, routes)
    base, results = fixes.check_routes(server, routes, ca_file=args.ca_file,
                                       timeout=min(args.timeout, 10))
    if base is None:
        problem("no piece here has a public address yet (`w4ve configure <piece>`), "
                "or give one: w4ve http check --url https://...")
        return 2
    say(f"Asking {base} for {len(routes)} route{'s' if len(routes) != 1 else ''}, like a player would")
    for result in results:
        mark = Out.sym('ok' if result.ok else 'bad')
        say(f"  {mark} {result.path:<22} {result.said}")
        if result.finding:
            findings.append(result.finding)
    seen = set()
    for finding in findings:
        key = (finding.code, finding.fix)
        if key in seen:
            continue
        seen.add(key)
        show_finding(finding)
    bad = [r for r in results if not r.ok]
    if not bad and not findings:
        Output().card("Every public route answers", None)
        return 0
    Output().card(f"{len(bad)} of {len(results)} routes fail", None, kind='bad')
    return 1


def cmd_http(args, index):
    """Print the web server configuration the installed pieces need."""
    if args.flavour == 'check':
        if args.out:
            problem('http check does not write a proxy configuration')
            return 2
        if not args.url:
            return http_check_all(args)
        import httpprobe
        result = httpprobe.check(args.url,expected_status=args.expected_status,software=args.expect_software or '',
            capabilities=args.capability or [],ca_file=args.ca_file,timeout=args.timeout,dry_run=args.dry_run)
        if getattr(args, 'json', False):
            print(json.dumps(result,sort_keys=True))
        else:
            # 20-dic: a person got {"ok": false, "reason": "invalid_json"}.
            said = PROBE_REASONS.get(result['reason'], result['reason'].replace('_', ' '))
            status = f" (HTTP {result['status']})" if result.get('status') else ''
            say(f"{Out.sym('ok' if result['ok'] else 'bad')} {args.url}: {said}{status}")
        return 0 if result['ok'] else 1
    server = need_server(args)
    if server is None:
        return 2
    routes = http_routes(server)
    if not routes:
        say("no piece here asks for anything on the public side")
        # 20-dic: followed by "✓ Web server configuration written" with no file.
        args.nothing_written = True
        return 0
    text = (render_caddy if args.flavour == "caddy" else render_nginx)(server, routes)
    # Said on stderr: `w4ve http caddy > Caddyfile` must stay a clean file.
    import fixes
    for finding in fixes.check_permissions(server, routes):
        show_finding(finding, Output(sys.stderr))
    if args.out:
        if args.dry_run:
            note('preview only; no proxy file or deployment state written')
            print(text)
            return 0
        try:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        except PermissionError:
            # 20-dic, nginx test: `--out /etc/nginx/...` as the server's user
            # ended in "unexpected error: PermissionError" and "-> w4ve doctor".
            # /etc belongs to root: print it and let sudo write it.
            problem(f"cannot write {args.out}: that folder belongs to root, not to you")
            say(Out.dim("  Nothing was written. Let sudo write it instead:"))
            Output().then(f"w4ve http {args.flavour} | sudo tee {shlex.quote(str(args.out))} >/dev/null")
            return 1
        say(f"{Out.ok('written')}  {args.out}")
        if args.flavour == "nginx":
            # These are `location` blocks: they only work inside a server { }
            # (conf.d/ is read at the http level and nginx -t refuses them).
            say(Out.dim("  then: include it inside the server { } of your https address,"))
            say(Out.dim("  then: sudo nginx -t && sudo systemctl reload nginx"))
        server.state["http_generated"] = {r["name"]: r["path"] for r in routes}
        server.save_state()
        return 0
    print(text)
    return 0


# -------------------------------------------------------------------- storage

def storage_areas(server):
    out = []
    for name, entry in (server.config.get("storage") or {}).items():
        if not isinstance(entry, dict) or not entry.get("dir"):
            continue
        out.append({"name": name, "dir": entry["dir"],
                    "quota": entry.get("quota"), "keep": entry.get("keep"),
                    "by": entry.get("by", "mtime"), "why": entry.get("why", "")})
    return out


def cmd_storage(args, index):
    """What the pieces are keeping on this disk, and whether it fits."""
    server = need_server(args)
    if server is None:
        return 2
    module = settings_module()
    rt = runtime_module()
    areas = storage_areas(server)
    if not areas:
        say("no piece here declares any storage")
        return 0
    trouble = 0
    for area in areas:
        folder = Path(server.root) / area["dir"]
        used, files = (rt.folder_usage(folder) if rt
                       else _usage_fallback(folder))
        quota = module.parse_size(area["quota"]) if area["quota"] else None
        label = module.human_size(used)
        if quota:
            share = used * 100 // quota if quota else 0
            label += f" of {module.human_size(quota)} ({share}%)"
            if used > quota:
                trouble += 1
        head = Out.warn(area["name"]) if quota and used > quota else Out.ok(area["name"])
        say(f"{head}  {label}  {files} files  {Out.dim(area['dir'])}")
        if area["why"]:
            say(Out.dim(f"   {area['why']}"))
        if args.purge and rt:
            if args.dry_run:
                say(Out.dim("   would make room now"))
                continue
            freed, gone = rt.purge_area(folder, quota,
                                        module.parse_time(area["keep"]) if area["keep"] else None,
                                        area["by"])
            if gone:
                say(f"   {Out.ok('freed')} {module.human_size(freed)} in {gone} files")
    if trouble:
        problem(f"{trouble} over its ceiling: `w4ve storage --purge` makes room")
        return 1
    return 0


def _usage_fallback(folder):
    total, count = 0, 0
    for path in Path(folder).rglob("*"):
        if path.is_file():
            total += path.stat().st_size
            count += 1
    return total, count


# ------------------------------------------------------------------- packages

def package_module():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import package
        return package
    except ImportError:
        return None


def human_plan(actions):
    """One sentence: what installing this puts on the server."""
    parts = []
    services = [a['name'] for a in actions if a['kind'] == 'service']
    if services:
        parts.append('a background service (' + ', '.join(services) + ')')
    mods = [a for a in actions if a['kind'] not in ('service', 'watch', 'http', 'storage', 'timer', 'asset', 'client')
            and str(a.get('dest', '')).startswith('mods/')]
    if mods:
        parts.append(f"{'a mod' if len(mods) == 1 else str(len(mods)) + ' mods'} in mods/ (loads at the next restart)")
    clients = [a for a in actions if a['kind'] == 'client']
    if clients:
        parts.append(f"{len(clients)} versions of the player mod to download")
    if any(a['kind'] == 'http' for a in actions):
        parts.append('a web address for players and other servers')
    if any(a['kind'] == 'storage' for a in actions):
        parts.append('space for uploads')
    if not parts:
        return 'Installs its files.'
    return 'Installs ' + (', '.join(parts[:-1]) + ' and ' + parts[-1] if len(parts) > 1 else parts[0]) + '.'


def asset_plan_summary(actions):
    assets = [action for action in actions if action['kind'] == 'asset']
    folders = sorted({str(Path(action['dest']).parent) for action in assets})
    return f"  {len(assets)} service files in {len(folders)} folders (full file plan: w4ve install <package> --dry-run)" if assets else ''


def install_packages(server, paths, args, report=True):
    """Install `.w4ve` files: a piece that arrives whole, second half included.

    `report=False` is for the catalog path, which installs a package on its way
    through and reports once at the end for everything it installed. Without
    it the pending-restart notice comes out twice.
    """
    pkg = package_module()
    if pkg is None:
        problem("this w4ve cannot read packages (package.py is missing)")
        return 2
    if not args.dry_run:
        check_interrupted(server)
    changed = 0
    for path in paths:
        path = Path(path)
        if not path.exists():
            problem(f"{path} does not exist")
            return 1
        try:
            install = pkg.Install(path, server)
            actions, problems = install.plan()
        except pkg.PackageError as exc:
            problem(str(exc))
            return 1
        manifest = install.manifest
        say(f"{Out.bold(manifest.name)}  {manifest.version}")
        for issue in problems:
            problem(issue)
        if problems:
            return 1

        already = server.installed(manifest.id)
        if not args.dry_run:
            # What it is and what it puts here, in words; the technical plan
            # is what --dry-run is for (4-nov: twenty lines of routes and
            # timers to someone who wanted a chat).
            if getattr(manifest, 'summary', None) or (getattr(manifest, 'data', None) or {}).get('summary'):
                say(Out.dim('  ' + (getattr(manifest, 'summary', None) or manifest.data['summary'])))
            say('  ' + human_plan(actions))
            say(Out.dim('  Every file and route: add --dry-run'))
        for action in actions:
            if not args.dry_run:
                continue
            if action["kind"] == "service":
                say(f"  service   {action['name']}  "
                    + Out.dim(" ".join(action["component"]["command"])))
            elif action["kind"] == "watch":
                component = action["component"]
                say(f"  watch     {action['name']}  "
                    + Out.dim(f"on {component['on']} -> {component['do']}"))
            elif action["kind"] == "http":
                component = action["component"]
                where = component.get("serve") or component.get("proxy")
                say(f"  http      {component['path']}  "
                    + Out.dim(f"-> {where}"))
            elif action["kind"] == "storage":
                component = action["component"]
                say(f"  storage   {action['name']}  "
                    + Out.dim(f"{component['dir']}"
                              f"{', up to ' + component['quota'] if component.get('quota') else ''}"
                              f"{', kept ' + component['keep'] if component.get('keep') else ''}"))
            elif action["kind"] == "timer":
                component = action["component"]
                say(f"  timer     {action['name']}  "
                    + Out.dim(f"every {component['every']}"))
            else:
                say(f"  {action['kind'].ljust(9)} {action['dest']}  "
                    + Out.dim(action["reload"]))
        if args.dry_run:
            say(Out.dim("dry run, nothing was written"))
            continue
        if already and already.get("version") == manifest.version and not args.force:
            note(f"{manifest.id} {manifest.version} is already installed")
            continue
        if already:
            # An update, not a removal: what was answered stays.
            remove_package(server, manifest.id, args, quiet=True,
                           keep_settings=True)
        try:
            if manifest.id == 'wavechat-server':
                import sourceprep
                sourceprep.ensure_fabric_api(server)
            record = install.apply(actions)
            install.commit()
        except pkg.PackageError as exc:
            problem(str(exc))
            return 1
        except OSError as exc:
            problem(f"{manifest.id} was not installed, and nothing changed: {exc}")
            return 1
        except ValueError as exc:
            problem(f'cannot install the Minecraft dependency: {exc}')
            return 1
        changed += 1
        JUST_INSTALLED.append(manifest.id)
        server.set_pin(manifest.id, manifest.version)
        say(f"{Out.sym('ok')} {manifest.id} {manifest.version} installed")
        if getattr(args, 'dry_run', False) and record.get("services"):
            say(Out.dim(f"    services in w4ve.toml: "
                        f"{', '.join(record['services'])}"))
            say(Out.dim("    `w4ve run` watches them like it watches the server"))
        for name in record.get("watches") or []:
            entry = (server.config.get("watch") or {}).get(name) or {}
            say(Out.dim(f"    watch {name}: {entry.get('why') or entry.get('on')}"))
        for name in record.get("timers") or []:
            entry = (server.config.get("timer") or {}).get(name) or {}
            say(Out.dim(f"    timer {name} every {entry.get('every')}"
                        f"{': ' + entry['why'] if entry.get('why') else ''}"))
        if record.get("storage"):
            say(Out.dim(f"    storage: {', '.join(record['storage'])}  "
                        f"(`w4ve storage` says how full)"))
        if record.get("http"):
            say(Out.dim(f"    public routes: {', '.join(record['http'])}  "
                        f"(`w4ve http` writes the web server config)"))
        finished = finish_install(server, manifest.id, args)
        if finished:
            return finished
    return report_pending(server, changed, args) if report else 0


def finish_install(server, pid, args):
    """The last stretch: answer what it needs, then say what is left to do.

    A piece that installs and then sits there unconfigured is a piece that
    looks broken. Asking here, while the person is still watching the command
    they just ran, is the difference between five minutes and a support thread.
    """
    entry = server.state["pieces"].get(pid) or {}
    missing = missing_settings(server, pid)
    if missing and sys.stdin.isatty() and not args.dry_run:
        say()
        say(Out.bold(f"{pid}: {len(missing)} required answer"
                     f"{'s' if len(missing) != 1 else ''}, plus optional settings."))
        if ask("answer them now?", default=True):
            configure_args = argparse.Namespace(
                id=pid, all=False, show=False, set=None,
                dir=getattr(args, "dir", None), dry_run=False, yes=True)
            return cmd_configure(configure_args, None)
    if missing:
        say(Out.warn(f"    not configured yet: `w4ve configure {pid}`"))
    elif not args.dry_run:
        # An update (or a reinstall) arrives with the settings already answered,
        # so configure never runs and the pairing files the new copy needs were
        # never written: the hub lost its identity and servers got 401 (4-nov).
        # Pairing is idempotent: the same community and secret come back.
        paired = _configure_pairing(Server(server.root), pid, server.state["pieces"].get(pid) or entry)
        if paired:
            return paired
        prepared = prepare_configured_piece(Server(server.root), pid, args)
        if prepared:
            return prepared
    if not missing:
        setup_next_step(Server(server.root), pid, entry)
    return 0


def remove_package(server, pid, args, quiet=False, keep_settings=False):
    pkg = package_module()
    if pkg is None:
        problem("this w4ve cannot read packages (package.py is missing)")
        return 0
    if args.dry_run:
        entry = server.installed(pid) or {}
        for relative in (entry.get("files") or {}):
            say(f"would delete {relative}")
        return 0
    result = pkg.remove(server, pid, keep_settings=keep_settings)
    if result is None:
        return 0
    server.remove_pin(pid)
    if not quiet:
        say(f"{Out.sym('ok')} removed {pid}"
            + (f" ({len(result['removed'])} files)" if result["removed"] else ""))
        for relative in result["changed"]:
            note(f"left {relative} alone: it changed since we wrote it")
        if result["services"]:
            say(Out.dim(f"    services taken out of w4ve.toml: "
                        f"{', '.join(result['services'])}"))
    return 1


def cmd_repair(args, index):
    """Undo an install that was killed halfway, on purpose rather than by luck."""
    pkg = package_module()
    if pkg is None:
        problem("this w4ve cannot read packages (package.py is missing)")
        return 2
    server = need_server(args)
    found = pkg.interrupted(server)
    if not found:
        say(f"{Out.sym('ok')} nothing to repair")
        return 0
    say(f"an install of {Out.bold(found['piece'])} {found['version']} "
        f"never finished")
    for step in found["steps"]:
        if step.get("op") == "write":
            say(Out.dim(f"    would undo {step['path']}"))
    if args.dry_run:
        return 0
    if not (args.yes or ask("roll it back?", default=True)):
        return 0
    result = pkg.roll_back_interrupted(server)
    say(f"{Out.sym('ok')} {len(result['undone'])} removed, "
        f"{len(result['restored'])} put back")
    for path in result["kept"]:
        note(f"could not undo {path}, look at it by hand")
    return 0


def cmd_pack(args, index):
    """Build a `.w4ve` out of a folder, so a piece can ship whole."""
    pkg = package_module()
    if pkg is None:
        problem("this w4ve cannot build packages (package.py is missing)")
        return 2
    try:
        target, manifest = pkg.pack(args.folder, args.out)
    except pkg.PackageError as exc:
        for line in str(exc).splitlines():
            problem(line)
        return 1
    size = target.stat().st_size
    say(f"{Out.sym('ok')} {target}  ({size // 1024} KB)")
    for component in manifest.components:
        kind = component.get("kind", "?")
        if kind == "watch":
            say(Out.dim(f"    watch    {component['name']}  "
                        f"-> {component.get('do')}"))
        elif kind == "http":
            where = component.get("serve") or component.get("proxy")
            say(Out.dim(f"    http     {component['path']}  -> {where}"))
        elif kind in ("service", "storage", "timer"):
            say(Out.dim(f"    {kind.ljust(8)} {component['name']}"))
        else:
            say(Out.dim(f"    {kind.ljust(8)} {component.get('file', '?')}"))
    return 0


# -------------------------------------------------------------------- runtime

def read_mcdr_config(root):
    """The handful of keys MCDR's `config.yml` holds that a cutover needs.

    Read by hand rather than with a YAML library, for the same reason the rest
    of this program has none: it must run on a server where nothing was
    installed first. The keys wanted are flat strings at the top level, which
    is the easy half of YAML.
    """
    path = Path(root) / "config.yml"
    if not path.is_file():
        return None
    wanted = ("working_directory", "start_command", "handler", "encoding",
              "decoding", "language")
    found = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for raw in text.splitlines():
        if raw[:1].isspace() or raw.lstrip().startswith("#"):
            continue                     # nested, or a comment
        key, sep, value = raw.partition(":")
        if not sep or key.strip() not in wanted:
            continue
        value = value.split(" #", 1)[0].strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value:
            found[key.strip()] = value
    return found or None


def rcon_of(game_dir):
    """(enabled, port) from a server.properties, or (None, None)."""
    path = Path(game_dir) / "server.properties"
    if not path.is_file():
        return None, None
    enabled, port = False, None
    try:
        for line in path.read_text(errors="replace").splitlines():
            key, sep, value = line.partition("=")
            if not sep:
                continue
            if key.strip() == "enable-rcon":
                enabled = value.strip().lower() == "true"
            elif key.strip() == "rcon.port":
                port = value.strip()
    except OSError:
        return None, None
    return enabled, port


def cmd_preflight(args, index):
    """Can this server move to W4VE today? One command, one answer.

    Everything else in this program answers a piece of that question: which
    plugins load, what pip is missing, whether the layout is what it looks
    like. Asked separately they are five commands and a document; asked here
    they are one run and a verdict, which is what somebody standing in front of
    a live server at eleven at night actually needs.

    ⚠️ It works with no `w4ve.toml`, on purpose. The honest moment to ask "can
    I move?" is while MCDR is still the thing running, before anything has been
    written, and a check that demands you convert first is a check that arrives
    too late to be an answer.
    """
    root = Path(args.dir or ".").resolve()
    server = Server.find(str(root))
    if server and server.root != root:
        server = None                    # a w4ve.toml further up is not ours
    blockers, warnings, notes = [], [], []

    say(Out.bold(f"preflight  {root}"))
    say()

    # 1. What is here. Under MCDR the shape is unmistakable, and knowing it is
    # what makes every later answer specific rather than generic.
    mcdr_config = read_mcdr_config(root)
    plugins_dir = root / "plugins"
    permission = root / "permission.yml"
    if mcdr_config:
        say(f"{Out.ok('mcdr')}  config.yml found: this server runs MCDR today")
    elif plugins_dir.is_dir():
        say(f"{Out.warn('mcdr')}  plugins/ is here but there is no config.yml")
        notes.append("without MCDR's config.yml the start command has to be "
                     "written by hand")
    else:
        say(f"{Out.dim('mcdr')}  no MCDR here, so there is nothing to move from")

    # 2. Where Minecraft actually runs. Getting this wrong is the quiet kind of
    # wrong: plugins write to paths relative to it, so a backup lands in an
    # empty folder and reports success.
    declared = (mcdr_config or {}).get("working_directory") or "server"
    game_dir = root / declared
    if game_dir.is_dir():
        say(f"{Out.ok('layout')}  Minecraft runs in {declared}/")
    else:
        say(f"{Out.bad('layout')}  {declared}/ is not here")
        blockers.append(f"MCDR says the server lives in {declared}/, which does "
                        f"not exist")
    if server:
        if server.game_dir != declared:
            blockers.append(f"w4ve.toml says game_dir = \"{server.game_dir}\" "
                            f"and MCDR says {declared!r}: plugins write to paths "
                            f"relative to it, so this is the difference between "
                            f"a backup and an empty folder")
        else:
            notes.append(f"w4ve.toml already agrees: game_dir = {declared!r}")

    # 3. The start command. Copied, never guessed: the flags on it are somebody's
    # tuning and a rewritten line is a different server.
    start = (mcdr_config or {}).get("start_command")
    if start:
        say(f"{Out.ok('start')}  {Out.dim(start)}")
        if server and server.config.get("server", {}).get("start"):
            if server.config["server"]["start"].strip() != start.strip():
                warnings.append("w4ve.toml has a different start command than "
                                "MCDR's config.yml")
        elif server:
            blockers.append("w4ve.toml has no `start` line yet; copy MCDR's "
                            "start_command into it")
    elif mcdr_config:
        warnings.append("MCDR's config.yml has no start_command in it")

    # 4. The plugins, read rather than run.
    mcdr = mcdr_module()
    plugins = []
    if mcdr is None:
        blockers.append("this copy of w4ve cannot read MCDR plugins (the mcdr "
                        "package is missing next to w4ve.py)")
    elif not plugins_dir.is_dir():
        say(f"{Out.dim('plugins')}  no plugins/ folder")
    else:
        found = mcdr.report(plugins_dir)
        plugins = found["plugins"]
        broken = [p for p in plugins if p.problems]
        say(f"{Out.ok('plugins') if not broken else Out.warn('plugins')}  "
            f"{len(plugins)} found"
            + (f", {len(broken)} that do not even parse" if broken else ""))
        for plugin in broken:
            blockers.append(f"{plugin.path.name}: {plugin.problems[0]}")

    # 5. What pip is missing. Not installed here, ever: this says the line and
    # the operator decides. A plugin can also load fine and still be missing
    # something it only imports when somebody uses it.
    missing = []
    if plugins:
        try:
            from mcdr import requirements
        except ImportError:
            requirements = None
        if requirements:
            wanted = {}
            for plugin in plugins:
                for name in requirements.missing(plugin):
                    wanted.setdefault(name, []).append(plugin.id or plugin.path.name)
            missing = sorted(wanted)
            if missing:
                say(f"{Out.warn('python')}  {len(missing)} package"
                    f"{'s' if len(missing) != 1 else ''} some plugin asked for "
                    f"and this machine does not have")
                say(f"          {Out.dim(requirements.install_line(wanted))}")
                blockers.append("install those packages before the cutover: a "
                                "plugin missing one either will not load or "
                                "will die the first time somebody uses it")
            else:
                say(f"{Out.ok('python')}  every package the plugins declare is here")

    # 6. The staff list, which is the thing nobody notices is gone until
    # somebody who should be admin is not.
    if permission.is_file():
        try:
            from mcdr.permission import LEVELS, PermissionFile
        except ImportError:
            PermissionFile = None
        if PermissionFile is None:
            warnings.append("permission.yml is here but this w4ve cannot read it")
        else:
            complaints = []
            perms = PermissionFile(permission, on_problem=complaints.append)
            counted = {level: len(perms.players(LEVELS[level]))
                       for level in ("owner", "admin", "helper")}
            people = sum(counted.values())
            say(f"{Out.ok('permissions')}  {people} named "
                f"({counted['owner']} owner, {counted['admin']} admin, "
                f"{counted['helper']} helper)")
            for line in complaints:
                warnings.append(f"permission.yml: {line}")
    elif mcdr_config:
        warnings.append("no permission.yml: everybody would start as the "
                        "default level")

    # 7. RCON, which is the fallback channel for a server W4VE did not start.
    enabled, port = rcon_of(game_dir)
    if enabled is None:
        warnings.append(f"no server.properties in {declared}/ to check RCON")
    elif enabled:
        say(f"{Out.ok('rcon')}  on, port {port}")
    else:
        say(f"{Out.warn('rcon')}  off")
        notes.append("RCON off is workable but it is the fallback channel for "
                     "a server the guardian did not start")

    # 8. Java, because the version the server needs is not always the one on
    # PATH, and finding out at boot is a bad time.
    try:
        out = subprocess.run(["java", "-version"], capture_output=True,
                             text=True, timeout=10)
        found_java = re.search(r'"(\d+)', out.stderr or out.stdout)
        if found_java:
            say(f"{Out.ok('java')}  {found_java.group(1)} on PATH")
            if server and server.java and found_java.group(1) != server.java:
                warnings.append(f"w4ve.toml says Java {server.java}, PATH has "
                                f"{found_java.group(1)}")
    except (OSError, subprocess.SubprocessError):
        warnings.append("no `java` on PATH here (normal on a container host)")

    # The rehearsal. Off by default because it imports every plugin, which is
    # somebody else's code running on this machine, and that should be asked
    # for rather than assumed.
    if getattr(args, "load", False) and plugins:
        say()
        say(Out.dim("loading them for real, against nothing:"))
        load_plugins(server or _rootlike(root), plugins_dir)

    say()
    for line in blockers:
        say(f"{Out.bad('blocker')}  {line}")
    for line in warnings:
        say(f"{Out.sym('warn')} {line}")
    for line in notes:
        say(f"{Out.dim('note')}     {line}")
    say()
    if blockers:
        say(f"{Out.bad('not ready')}  {len(blockers)} thing"
            f"{'s' if len(blockers) != 1 else ''} to fix first")
        return 1
    say(f"{Out.ok('ready')}  nothing is in the way of a cutover")
    note("`w4ve migrate mcdr inspect --load` loads the plugins for real, "
         "which is the rehearsal")
    note("`w4ve migrate mcdr plan` says every step of the move, and the way back")
    return 0


# --------------------------------------------------------------- migrate mcdr
#
# docs/cutover-del-mirror.md, as a command. The rules come from the manifesto
# and from walking that document on a real MCDR install:
#
# - never two wrappers on one server: a cutover with MCDR still running is
#   refused, not warned about;
# - nothing of MCDR is moved, rewritten or deleted, so going back is starting
#   MCDR again, which was the step that made the whole thing safe to try;
# - every step says the next one, and `status` says where you are.

def migration_path(root):
    return Path(root) / "w4ve" / "migration.json"


def migration_state(root):
    try:
        return json.loads(migration_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_migration(root, data):
    path = migration_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def mcdr_processes(root):
    """(pid, command line) of every MCDR running from this folder, from /proc.

    Matched by working directory, because that is what makes two of them a
    danger: an MCDR for another server on the same machine is none of ours.
    """
    found = []
    proc = Path("/proc")
    if not proc.is_dir():
        return found
    root = Path(root).resolve()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            command = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
            command = command.decode("utf-8", "replace").strip()
            if "mcdreforged" not in command.lower():
                continue
            if Path(os.readlink(entry / "cwd")).resolve() != root:
                continue
        except OSError:
            continue
        found.append((int(entry.name), command))
    return found


def backup_line(root):
    """How this server already takes a backup, if one of its plugins does."""
    names = " ".join(p.name.lower() for p in (Path(root) / "plugins").glob("*")) \
        if (Path(root) / "plugins").is_dir() else ""
    if "primebackup" in names:
        return "!!pb make before-w4ve"
    if "quickbackup" in names:
        return "!!qb make before-w4ve"
    return None


def cmd_migrate(args, index):
    """Move a server from MCDReforged to W4VE, and back, one step at a time."""
    root = Path(args.dir or ".").resolve()
    step = args.step
    if step == "inspect":
        return cmd_preflight(args, index)
    if step == "status":
        return migrate_status(root)
    if not read_mcdr_config(root) and step in ("plan", "cutover"):
        problem("there is no MCDR here (no config.yml), so there is nothing to move from")
        note("a server without MCDR only needs `w4ve init`")
        return 1
    return {"plan": migrate_plan, "cutover": migrate_cutover,
            "verify": migrate_verify, "rollback": migrate_rollback}[step](root, args)


def migrate_status(root):
    state = migration_state(root)
    if not state:
        say("no migration started here")
        say(Out.dim("    `w4ve migrate mcdr plan` is where it starts"))
        return 0
    say(f"from {state.get('from', 'mcdr')}: {Out.bold(state.get('phase', '?'))}"
        f"  {Out.dim(state.get('at', ''))}")
    for when, what in state.get("history", []):
        say(Out.dim(f"  {when}  {what}"))
    following = {"planned": "w4ve migrate mcdr cutover, with MCDR stopped",
                 "cutover": "w4ve run, then w4ve migrate mcdr verify",
                 "verified": "keep it running a few days; rollback stays possible",
                 "rolled_back": "start MCDR as before"}.get(state.get("phase"))
    if following:
        say(f"next: {following}")
    return 0


def _record(root, phase, what, **extra):
    state = migration_state(root)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    state.setdefault("from", "mcdr")
    state.update(extra, phase=phase, at=stamp)
    state.setdefault("history", []).append([stamp, what])
    save_migration(root, state)
    return state


def migrate_plan(root, args):
    mcdr = read_mcdr_config(root)
    game_dir, _ = detect_game_dir(root, mcdr)
    start = mcdr.get("start_command") or ""
    running = mcdr_processes(root)
    backup = backup_line(root)
    has_toml = (root / "w4ve.toml").exists()

    say(Out.bold(f"Moving {root.name} from MCDR to W4VE"))
    say()
    say(Out.bold("Before"))
    say(f"  1. a backup with what you already use"
        + (f": {backup}" if backup else ", whatever that is"))
    say("  2. `w4ve migrate mcdr inspect --load` says ready, which loads your "
        "plugins against nothing")
    say()
    say(Out.bold("The move"))
    say("  3. stop MCDR. Stop it, do not uninstall it: plugins/, config/, "
        "config.yml, permission.yml")
    say(f"     and {game_dir}/ all stay exactly where they are")
    say("  4. `w4ve migrate mcdr cutover`: "
        + ("checks w4ve.toml against MCDR's config.yml"
           if has_toml else
           f"writes w4ve.toml (game in {game_dir}/, start command copied as it is)")
        + ", keeps a copy of config.yml and permission.yml in w4ve/migration/")
    say("  5. start it with `w4ve run`. In a panel or a container, that is the "
        "new startup command:")
    say("     the guardian is the main process, not a wrapper inside another one")
    say("  6. `w4ve migrate mcdr verify`: the server is ready, the plugins loaded, "
        "your staff list is there")
    say()
    say(Out.bold("Going back, at any point"))
    say("  stop W4VE (`w4ve migrate mcdr rollback`) and start MCDR the way you "
        "always did"
        + (f":\n     {running[0][1]}" if running else ""))
    say(Out.dim("  MCDR never reads w4ve.toml or w4ve/, so nothing has to be undone"))
    if start:
        say()
        say(Out.dim(f"start command that will be copied: {start}"))
    if not args.dry_run:
        _record(root, "planned", "plan shown",
                game_dir=game_dir,
                **({"mcdr_command": running[0][1]} if running else {}))
    return 0


def migrate_cutover(root, args):
    running = mcdr_processes(root)
    if running:
        problem(f"MCDR is still running here (pid {running[0][0]}). Stop it first: "
                "two wrappers on one server is how a world gets corrupted")
        return 1
    # The inspection again, silently: what was ready an hour ago may not be.
    with contextlib.redirect_stdout(io.StringIO()):
        ready = cmd_preflight(argparse.Namespace(dir=str(root), load=False), None)
    if ready != 0:
        problem("the inspection finds something in the way; "
                "`w4ve migrate mcdr inspect` says what")
        return 1
    mcdr = read_mcdr_config(root)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    snapshot = root / "w4ve" / "migration" / f"mcdr-{stamp}"
    keep = [name for name in ("config.yml", "permission.yml") if (root / name).is_file()]
    say(Out.bold("Cutover"))
    say(f"  copy {', '.join(keep)} into {snapshot.relative_to(root)}/")
    if not (root / "w4ve.toml").exists():
        say("  write w4ve.toml from MCDR's config.yml")
    say(Out.dim("  nothing of MCDR is moved or deleted"))
    if args.dry_run:
        say(Out.dim("\ndry run, nothing was written"))
        return 0
    snapshot.mkdir(parents=True, exist_ok=True)
    for name in keep:
        shutil.copy2(root / name, snapshot / name)
    if not (root / "w4ve.toml").exists():
        try:
            catalog = load_index(getattr(args, "index", None))
        except SystemExit:
            catalog = None
        code = cmd_init(argparse.Namespace(
            dir=str(root), name=None, mc=None, client=False, force=False,
            dry_run=False, yes=True, create=False, accept_eula=False,
            memory=None, quiet_next=True), catalog)
        if code != 0:
            return code
    _record(root, "cutover", "MCDR stopped, w4ve.toml in place",
            snapshot=str(snapshot.relative_to(root)),
            start=(mcdr or {}).get("start_command") or "")
    say()
    say(f"{Out.sym('ok')} ready for W4VE")
    say(f"Next: {Out.bold('w4ve run')}  (in a panel: make it the startup command), "
        f"then {Out.bold('w4ve migrate mcdr verify')}")
    return 0


def migrate_verify(root, args):
    server = Server(root) if (root / "w4ve.toml").exists() else None
    if server is None:
        problem("no w4ve.toml here yet: `w4ve migrate mcdr cutover` comes first")
        return 1
    rt = need_runtime()
    if rt is None:
        return 2
    checks = []

    def check(ok, what, detail=""):
        checks.append(ok)
        mark = Out.sym('ok') if ok else Out.sym('bad')
        say(f"  {mark}  {what}" + (Out.dim(f"  {detail}") if detail else ""))

    client = rt.Client(root)
    live = client.call({"cmd": "status"}) if client.connected() else None
    check(bool(live and live.get("ok")), "the guardian is running",
          "" if live else "start it with `w4ve run`")
    process = next((p for p in (live or {}).get("processes", [])
                    if p.get("name") == "server"), None)
    check(bool(process and process.get("state") == "running" and process.get("ready")),
          "the server is up and ready",
          (process or {}).get("state", "not running"))
    others = mcdr_processes(root)
    check(not others, "MCDR is not running at the same time",
          f"pid {others[0][0]}" if others else "")
    mcdr = mcdr_module()
    expected = []
    if mcdr is not None and (root / "plugins").is_dir():
        expected = mcdr.report(root / "plugins")["plugins"]
    plugins = (live or {}).get("plugins") or {}
    loaded = plugins.get("loaded") or []
    # The same plugins, by id, not the same number of them: one missing and
    # one extra add up to the right count (found by review). A plugin that
    # already has a problem on disk would not load under MCDR either.
    wanted = {plugin.id for plugin in expected if not plugin.problems}
    missing = sorted(wanted - set(loaded))
    detail = "; ".join(str(p) for p in (plugins.get("problems") or [])[:3])
    if missing:
        detail = "missing: " + ", ".join(missing[:5]) + (("; " + detail) if detail else "")
    check(not missing and not plugins.get("problems"),
          f"{len(wanted) - len(missing)} of {len(wanted)} plugins loaded", detail)
    permission = root / "permission.yml"
    if permission.is_file():
        try:
            from mcdr.permission import LEVELS, PermissionFile
            perms = PermissionFile(permission, on_problem=lambda line: None)
            owners = len(perms.players(LEVELS["owner"])) + len(perms.players(LEVELS["admin"]))
            # Read is what is checked. A community without named staff in
            # that file is a real setup, not a failed migration.
            check(True, "your staff list is read",
                  f"{owners} owner or admin" if owners else "nobody named as owner or admin")
        except ImportError:
            check(False, "your staff list is read", "this w4ve cannot read permission.yml")
    say()
    if all(checks):
        if not args.dry_run:
            _record(root, "verified", "verify passed")
        say(f"{Out.ok('verified')}  W4VE runs this server")
        say(Out.dim("    keep it a few days; `w4ve migrate mcdr rollback` still "
                    "goes back while MCDR's files are untouched"))
        return 0
    say(f"{Out.bad('not yet')}  {checks.count(False)} check"
        f"{'s' if checks.count(False) != 1 else ''} failed")
    return 1


def migrate_rollback(root, args):
    state = migration_state(root)
    rt = runtime_module()
    client = rt.Client(root) if rt is not None and (root / "w4ve.toml").exists() else None
    connected = bool(client and client.connected())
    say(Out.bold("Going back to MCDR"))
    if connected:
        say("  stop the server under W4VE, saving first, then the guardian")
    say("  leave every file where it is: MCDR never reads w4ve.toml or w4ve/")
    if args.dry_run:
        say(Out.dim("\ndry run, nothing was stopped"))
        return 0
    if connected:
        if not args.yes and sys.stdin.isatty() and not ask(
                "Stop the server now? Players on it are disconnected", default=False):
            say("nothing was stopped")
            return 0
        reply = client.call({"cmd": "stop", "process": "server"}, timeout=180)
        if not reply.get("ok"):
            problem(reply.get("error") or reply.get("message") or "the stop failed")
            return 1
        client.call({"cmd": "shutdown"}, timeout=30)
        say(f"{Out.sym('ok')} stopped")
    _record(root, "rolled_back", "back to MCDR")
    say()
    command = state.get("mcdr_command") or "python3 -m mcdreforged"
    say(f"Now start MCDR the way you always did: {Out.bold(command)}")
    say(Out.dim("  in a panel: put the old startup command back"))
    return 0


class _rootlike:
    """Just enough of a server for the rehearsal, when there is no w4ve.toml.

    The whole point of preflight is answering before anything is written, and
    the rehearsal only needs to know where the folder is.
    """

    def __init__(self, root):
        self.root = Path(root)
        self.config = {}
        self.mc = None


def mcdr_module():
    """The MCDR plugin reader, if this copy of w4ve ships it."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from mcdr import loader
        return loader
    except ImportError:
        return None


# What `w4ve plugins <action>` sends to a running guardian. Kept as a table
# rather than an if-chain because the command names are the same ones typed in
# game, and one list is how they stay that way.
LIVE_PLUGIN_ACTIONS = {
    "reload": ("!!w4ve plugin reload %s", "which plugin"),
    "unload": ("!!w4ve plugin unload %s", "which plugin"),
    "load": ("!!w4ve plugin load %s", "which file"),
    "enable": ("!!w4ve plugin enable %s", "which file"),
    "disable": ("!!w4ve plugin disable %s", "which plugin"),
    "refresh": ("!!w4ve refresh", None),
    "list": ("!!w4ve plugin list", None),
    "status": ("!!w4ve status", None),
}


def guess_interpreter(root):
    """A virtualenv sitting in the server folder, if there is one.

    Looked for rather than demanded: somebody migrating from MCDR almost
    certainly has one, because that is how MCDR is installed, and making them
    pass a flag to be told the truth is a good way to be told a lie.
    """
    for name in ("venv", ".venv", "env"):
        candidate = Path(root) / name / "bin" / "python"
        if candidate.exists():
            return str(candidate)
    return None


# ------------------------------------------------------------------- backups
#
# Two different things, and the manifesto is explicit about not mixing them.
# The configuration of a server (w4ve.toml, its state and secrets, MCDR's and
# the game's config files) is W4VE's to keep: small, exact, and restorable with
# a plan. The world is not: a consistent copy of a live world needs a mature
# engine, and PrimeBackup or QuickBackupM already is one, so W4VE asks the one
# this server runs instead of writing a worse one. A backup is not valid because
# its file exists: every snapshot carries the hash of every file in it, and
# `verify` checks them.

BACKUP_KEEP = 20
BACKUP_FILE_LIMIT = 32 * 1024 * 1024
CONFIG_FILES = ("server.properties", "whitelist.json", "ops.json",
                "banned-players.json", "banned-ips.json", "eula.txt")
NEVER_IN_A_SNAPSHOT = {"__pycache__", ".venv", "venv", "run", "backups", "migration"}


def backups_dir(root):
    return Path(root) / "w4ve" / "backups"


def config_paths(server):
    """Every file a config snapshot holds, relative to the server root."""
    root = server.root
    game = (root / server.game_dir).resolve()
    picked = []

    def take(path):
        if path.is_file() and not path.is_symlink():
            picked.append(path)

    def take_tree(folder):
        if not folder.is_dir():
            return
        for path in sorted(folder.rglob("*")):
            parts = set(path.relative_to(folder).parts)
            if parts & NEVER_IN_A_SNAPSHOT:
                continue
            take(path)

    for name in ("w4ve.toml", "config.yml", "permission.yml"):
        take(root / name)
    for name in ("state.json", "secrets.json", "api-tokens.json", "migration.json", "notes.md"):
        take(root / "w4ve" / name)
    take_tree(root / "w4ve" / "identity")
    take_tree(root / "config")
    for name in CONFIG_FILES:
        take(game / name)
    if game != root.resolve():
        take_tree(game / "config")
    seen, out = set(), []
    for path in picked:
        relative = path.resolve().relative_to(root.resolve()).as_posix()
        if relative not in seen:
            seen.add(relative)
            out.append(relative)
    return out


def read_backup(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_backups(root):
    folder = backups_dir(root)
    found = [read_backup(p) for p in sorted(folder.glob("config-*.json"))] \
        if folder.is_dir() else []
    return [b for b in found if b]


def write_backup_record(root, record):
    path = backups_dir(root) / f"{record['id']}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def take_config_snapshot(server, note_text="", kind="manual", keep=()):
    """Write one config snapshot and its record. Returns the record.

    `keep` are snapshot ids the pruning must not touch this time: the one a
    restore is about to open is the obvious one.
    """
    import tarfile
    root = server.root
    folder = backups_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    ident = f"config-{stamp}"
    n = 1
    while (folder / f"{ident}.tar.gz").exists():
        n += 1
        ident = f"config-{stamp}-{n}"
    files, skipped = {}, []
    archive = folder / f"{ident}.tar.gz"
    temporary = folder / f".{ident}.tar.gz.part"
    # 600 from the first byte: it has the secrets in it.
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as raw, \
            tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for relative in config_paths(server):
            path = root / relative
            try:
                if path.stat().st_size > BACKUP_FILE_LIMIT:
                    skipped.append(f"{relative} (larger than 32 MB)")
                    continue
                data = path.read_bytes()
            except OSError as err:
                skipped.append(f"{relative} ({err.strerror or err})")
                continue
            info = tarfile.TarInfo(relative)
            info.size = len(data)
            info.mode = path.stat().st_mode & 0o777
            info.mtime = int(path.stat().st_mtime)
            tar.addfile(info, io.BytesIO(data))
            files[relative] = hashlib.sha256(data).hexdigest()
    os.replace(temporary, archive)
    record = {"id": ident, "kind": kind, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "note": note_text, "archive": archive.name,
              "archive_sha256": sha256_of(archive), "files": files,
              "skipped": skipped, "verified": None}
    write_backup_record(root, record)
    prune_backups(root, keep=(*keep, ident))
    return record


def prune_backups(root, keep=()):
    """Keep the newest BACKUP_KEEP snapshots. A pre-restore one is never pruned
    while it is among the newest, because it is how a restore is undone, and
    nothing in `keep` is pruned at all (found by review: restoring the oldest
    with the retention full deleted it before it was opened)."""
    records = sorted(list_backups(root), key=lambda r: r["created"])
    for record in records[:-BACKUP_KEEP]:
        if record["id"] in keep:
            continue
        for name in (record["archive"], f"{record['id']}.json"):
            (backups_dir(root) / name).unlink(missing_ok=True)


def verify_backup(root, record):
    """(ok, problems): the archive matches its hash and every file its own."""
    import tarfile
    archive = backups_dir(root) / record["archive"]
    if not archive.is_file():
        return False, ["the archive is gone"]
    if sha256_of(archive) != record["archive_sha256"]:
        return False, ["the archive changed since it was written"]
    problems, seen = [], set()
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar.getmembers():
                expected = record["files"].get(member.name)
                if expected is None or not member.isfile():
                    problems.append(f"{member.name} is not in the record")
                    continue
                data = tar.extractfile(member).read()
                if hashlib.sha256(data).hexdigest() != expected:
                    problems.append(f"{member.name} does not match its hash")
                seen.add(member.name)
    except (OSError, tarfile.TarError) as err:
        return False, [f"the archive cannot be read: {err}"]
    for name in set(record["files"]) - seen:
        problems.append(f"{name} is missing from the archive")
    return not problems, problems


def world_provider(server):
    """(name, command) of the world backup engine this server already runs."""
    line = backup_line(server.root)
    if line and line.startswith("!!pb"):
        return "PrimeBackup", "!!pb make"
    if line and line.startswith("!!qb"):
        return "QuickBackupM", "!!qb make"
    return None, None


def server_running_under_guardian(server):
    rt = runtime_module()
    if rt is None:
        return None, False
    client = rt.Client(server.root)
    if not client.connected():
        return client, False
    live = client.call({"cmd": "status"})
    proc = next((p for p in (live or {}).get("processes", [])
                 if p.get("name") == "server"), None)
    return client, bool(proc and proc.get("state") in ("running", "starting"))


# ------------------------------------------------------------- one community
#
# A community is several Minecraft servers around one hub. The server where
# the hub lives is paired by `w4ve configure`; every other server joins with a
# code its operator hands over, the way a Discord invite works. Nobody copies
# a secret, a community id or an instance id between machines.

IDENTITY_FILE = "config/wavechat/w4ve-identity.json"
COMPANION_CONFIG = "config/wavechat/wavechat-server.json"


def _companion_settings(path, channel=None, *, options=None):
    """Turn on receiving and publishing in the companion's own config.

    The companion writes that file once with comments in it and never again,
    so it belongs to whoever edits it: only these two values are changed, in
    place, and everything else (comments included) stays as it was.
    """
    wanted = {"native_relay": "true", "native_capture_channel": json.dumps(channel)} if channel is not None else {}
    wanted.update({key: json.dumps(value) for key, value in (options or {}).items()})
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        body = ",\n".join(f'  "{key}": {value}' for key, value in wanted.items())
        path.write_text("{\n  // Written by w4ve. Every other option is described in the\n"
                        "  // file WaveChat writes; absent means its default.\n"
                        + body + "\n}\n", encoding="utf-8")
        return True
    text = path.read_text(encoding="utf-8")
    before = text
    for key, value in wanted.items():
        pattern = re.compile(r'("%s"\s*:\s*)("(?:[^"\\]|\\.)*"|true|false)' % key)
        if pattern.search(text):
            text = pattern.sub(lambda match: match.group(1) + value, text, count=1)
        else:
            text = text.replace("{", '{\n  "%s": %s,' % (key, value), 1)
    if text != before:
        path.write_text(text, encoding="utf-8")
    return text != before


def _paired_piece(server, wanted=None):
    """The installed piece that owns this server's community: (pid, entry)."""
    paired = {pid: entry for pid, entry in server.state["pieces"].items()
              if entry.get("pairing")}
    if wanted:
        if wanted not in paired:
            problem(f"{wanted} is not installed here, or does not pair servers")
            return None, None
        return wanted, paired[wanted]
    if not paired:
        problem("nothing here runs a community yet")
        say(Out.dim("  the server with the hub runs this; on another server, `w4ve join` is the one"))
        return None, None
    if len(paired) > 1:
        problem("more than one piece pairs servers here: " + ", ".join(sorted(paired)))
        say(Out.dim("  say which with --piece"))
        return None, None
    return next(iter(paired.items()))


def cmd_community(args, index):
    """Invite another server into this one's community, or list who is in it."""
    server = need_server(args)
    pid, entry = _paired_piece(server, args.piece)
    if pid is None:
        return 2
    from identity import Authority, IdentityDenied, IdentityConflict
    database = server.root / "w4ve/identity/authority.sqlite3"
    if not database.exists():
        problem(f"{pid} is not paired yet; `w4ve configure {pid}` does it")
        return 1
    authority = Authority(database)
    hub = str(server.settings_of(pid).get(entry["pairing"].get("url_setting", ""), "")).rstrip("/")

    if args.action == "invite":
        if not args.name:
            problem("say what the new server is called: `w4ve community invite cmp`")
            return 2
        if args.dry_run:
            say(f"would make a one-time code to add {args.name} to this community")
            return 0
        try:
            invite = authority.invite_server(pid, args.name)
        except ValueError as exc:
            problem(str(exc))
            return 2
        except IdentityConflict as exc:
            problem(str(exc))
            return 1
        except IdentityDenied:
            problem(f"{pid} is not paired yet; `w4ve configure {pid}` does it")
            return 1
        minutes = Authority.INVITE_LIFETIME // 60
        say(f"{Out.ok('invite')}  {Out.bold(invite['code'])}  for {args.name}, "
            f"good once, for {minutes} minutes")
        say()
        say("On the new server, in its folder:")
        say(Out.dim("  it joins this community, gets WaveChat, and is called "
                    f"`{args.name}` in /chat and in the labels"))
        Output().card(f'One-time invitation ready for {args.name}',
                      f"w4ve join {hub or '<this hub address>'} {invite['code']}")
        return 0

    try:
        community = json.loads((server.root / entry["pairing"]["consumer_config"])
                               .read_text(encoding="utf-8"))["community"]
        servers = authority.community_servers(community)["servers"]
    except (OSError, ValueError, KeyError, TypeError, IdentityDenied):
        problem(f"{pid} is not paired yet; `w4ve configure {pid}` does it")
        return 1
    if args.action in ("color", "label"):
        return _style_server(authority, community, servers, args)
    if args.json:
        emit_json("community", {"community": community, "hub": hub, "servers": servers})
        return 0
    say(f"{len(servers)} server{'s' if len(servers) != 1 else ''} in this community"
        + (f", around {hub}" if hub else ""))
    for row in servers:
        mark = "" if row["enabled"] else Out.dim("  (switched off)")
        tag = f"[{row['label']}] {row['color']}"
        say(f"  {row['name']:<14} {tag}{mark}")
    Output().card('Community membership checked', 'w4ve community invite <name>')
    return 0


def _style_server(authority, community, servers, args):
    """`w4ve community color cmp red`, `w4ve community label discord dc`."""
    from identity import SERVER_COLORS
    if not args.name or not args.value:
        problem(f"say which server and what: `w4ve community {args.action} cmp "
                + ("red`" if args.action == "color" else "c`"))
        if args.action == "color":
            say(Out.dim("  colours: " + ", ".join(SERVER_COLORS)))
        return 2
    row = next((r for r in servers if r["name"] == args.name), None)
    if row is None:
        problem(f"there is no server called {args.name}; the community has "
                + ", ".join(r["name"] for r in servers))
        return 1
    if args.dry_run:
        say(f"would set the {args.action} of {args.name} to {args.value}")
        return 0
    try:
        if args.action == "color":
            authority.style_instance(community, row["instance"], color=args.value)
        else:
            authority.style_instance(community, row["instance"], label=args.value)
    except ValueError as exc:
        problem(str(exc))
        return 2
    say(f"{Out.sym('ok')} {args.name}: {args.action} {args.value}")
    say(Out.dim("  the other servers pick it up within five minutes, or when they restart"))
    Output().card(f'{args.name} {args.action} saved', 'w4ve community list')
    return 0


def _read_lenient_json(path):
    """WaveChat's own config allows // comments; read it the way it does."""
    lines = [line for line in path.read_text(encoding="utf-8").splitlines()
             if not line.strip().startswith("//")]
    return json.loads("\n".join(lines))


def community_health(server, probe=None):
    """(problems, warnings) about this server's place in its community.

    Everything here is something that stops chat between servers without
    an error anywhere: the jar is missing, chat would be captured twice, the
    relay was switched off by hand, or the hub does not answer.
    """
    problems, warnings = [], []
    game = server.root / server.game_dir
    identity_file = game / IDENTITY_FILE
    if not identity_file.exists():
        return problems, warnings
    try:
        identity = json.loads(identity_file.read_text(encoding="utf-8"))
        hub = str(identity.get("public_url", "")).rstrip("/")
    except (OSError, ValueError):
        return [f"{IDENTITY_FILE} is unreadable; this server cannot vouch for its players"], warnings
    if os.name == "posix" and identity_file.stat().st_mode & 0o077:
        problems.append(f"{IDENTITY_FILE} is readable by other users: chmod 600 it (it holds this server's secret)")
    mods = game / "mods"
    if not (mods.is_dir() and any(mods.glob("wavechat-*.jar"))):
        problems.append("this server is in a community but has no WaveChat jar in mods/; "
                        "its chat reaches nobody (the hub lists the jar at /dl/latest.json)")
    settings = {}
    companion = game / COMPANION_CONFIG
    if companion.exists():
        try:
            settings = _read_lenient_json(companion)
        except (OSError, ValueError):
            warnings.append(f"{COMPANION_CONFIG} cannot be read; WaveChat uses its defaults")
    if settings.get("native_relay") is False:
        warnings.append(f"{COMPANION_CONFIG} turns the relay off: players here do not see the other servers")
    if settings.get("native_capture_channel") == "":
        warnings.append(f"{COMPANION_CONFIG} turns sending off: the other servers do not see this one")
    elif server.settings_of("wavechat-server").get("capture_game_chat") is True:
        problems.append("chat is captured twice: WaveChat already sends this server's chat, so turn "
                        "`capture_game_chat` off (`w4ve configure wavechat-server --set capture_game_chat=false`)")
    if hub:
        reached = (probe or _hub_answers)(hub)
        if reached is not True:
            warnings.append(f"the community's hub at {hub} does not answer ({reached}); "
                            "chat between servers waits for it")
    return problems, warnings


def _hub_answers(hub):
    try:
        with urllib.request.urlopen(urllib.request.Request(hub + "/hello", headers={"User-Agent": USER_AGENT}),
                                    timeout=5) as response:
            return True if response.status == 200 else f"HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return str(getattr(exc, "reason", exc))


def _companion_for(server, manifest_url):
    """(url, sha256, version) of the WaveChat jar for this Minecraft, or a reason."""
    try:
        manifest = json.loads(fetch(manifest_url, timeout=20))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return None, f"could not read {manifest_url}: {exc}"
    release = manifest.get(server.mc) if isinstance(manifest, dict) else None
    if not isinstance(release, dict) and isinstance(manifest, dict):
        # No build for exactly this version: the nearest one of the same line
        # below it (1.21 for 1.21.1), checked against the jar's own range once
        # it is here, never assumed.
        family = ".".join(str(server.mc).split(".")[:2])
        nearby = sorted((k for k in manifest if isinstance(manifest.get(k), dict)
                         and (k == family or k.startswith(family + "."))
                         and vtuple(k) <= vtuple(server.mc)), key=vtuple, reverse=True)
        release = manifest[nearby[0]] if nearby else None
    if not isinstance(release, dict):
        offered = ", ".join(sorted(manifest)) if isinstance(manifest, dict) else "nothing"
        return None, f"the hub has no WaveChat for Minecraft {server.mc} (it has {offered})"
    url, digest = release.get("url"), release.get("sha256")
    if (not isinstance(url, str) or not url.startswith("https://")
            or not isinstance(digest, str) or len(digest) != 64):
        return None, "the hub's download list is malformed"
    return (url, digest, str(release.get("version", "?"))), None


def cmd_join(args, index):
    """Join a community: spend the code, keep the identity, get WaveChat."""
    server = need_server(args)
    hub = args.hub.strip().rstrip("/")
    if not hub.startswith("https://"):
        hub = "https://" + hub.split("://", 1)[-1]
    code = args.code.strip().upper()
    if not re.fullmatch(r"W4-[2-9A-Z]{4}-[2-9A-Z]{4}", code):
        problem("a join code looks like W4-7K2P-9QXM; the operator of the hub's server gets one "
                "with `w4ve community invite <name>`")
        return 2
    from pairing import contained, write_owned
    game_root = server.root / server.game_dir
    try:
        target = contained(game_root, IDENTITY_FILE)
    except ValueError as exc:
        problem(str(exc))
        return 1
    if target.exists():
        try:
            current = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}
        problem("this server already belongs to a community"
                + (f" around {current['public_url']}" if current.get("public_url") else ""))
        say(Out.dim(f"  {target} says so; it is left as it is"))
        return 1
    if args.dry_run:
        say(f"would join the community around {hub} with {code}, write {IDENTITY_FILE} "
            "and add WaveChat to mods/")
        return 0

    try:
        import sourceprep
        with task('Preparing Fabric API', 1, 4) as progress:
            sourceprep.ensure_fabric_api(server)
            progress.update(100)
    except (OSError, ValueError, KeyError) as exc:
        problem(f'Fabric API is required before joining: {exc}')
        return 1

    request = urllib.request.Request(hub + "/v2/community/join", method="POST",
                                     data=json.dumps({"code": code}).encode("utf-8"),
                                     headers={"User-Agent": USER_AGENT,
                                              "Content-Type": "application/json"})
    try:
        with task('Joining the community', 2, 4) as progress:
            with urllib.request.urlopen(request, timeout=20) as response:
                answer = json.loads(response.read(16384))
            progress.update(100)
    except urllib.error.HTTPError as exc:
        try:
            reason = json.loads(exc.read(4096)).get("detail") or exc.reason
        except (ValueError, OSError):
            reason = exc.reason
        problem(f"the hub said no: {reason}")
        return 1
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        problem(f"could not reach the hub at {hub}: {exc}")
        return 1

    identity = answer.get("identity") if isinstance(answer, dict) else None
    if (not isinstance(identity, dict) or identity.get("schema") != 1
            or identity.get("owner") != "wavechat-server" or identity.get("audience") != "wavechat"
            or not all(isinstance(identity.get(name), str) for name in ("community", "instance", "secret"))
            or str(identity.get("public_url", "")).rstrip("/") != hub):
        problem("the hub answered something that is not a community identity; nothing was written")
        return 1
    try:
        with task('Saving this server identity', 3, 4) as progress:
            write_owned(target, identity)
            progress.update(100)
    except (ValueError, OSError) as exc:
        problem(f"joined, but could not keep the identity: {exc}")
        say(Out.dim("  the code is spent; ask for a new one once the folder is writable"))
        return 1
    name = str(answer.get("name", "?"))
    say(f"{Out.ok('joined')}  this server is {Out.bold(name)} in the community around {hub}")
    say(Out.dim(f"  identity in {IDENTITY_FILE} (mode 600); its secret is never printed"))
    channel = answer.get("channel")
    complete = True
    if isinstance(channel, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", channel):
        try:
            _companion_settings(contained(game_root, COMPANION_CONFIG), channel)
            say(Out.dim(f"  WaveChat here receives the community's chat and sends this server's to the WaveChat community channel {channel} (not a Discord channel)"))
        except (ValueError, OSError) as exc:
            problem(f"could not turn on WaveChat's relay in {COMPANION_CONFIG}: {exc}")
            complete = False
    else:
        problem("the hub did not say which channel this server's chat goes to; an older hub?")
        complete = False

    mods = game_root / "mods"
    progress = Progress('Preparing WaveChat', 4, 4)
    progress.update(0)
    present = sorted(mods.glob("wavechat-*.jar")) if mods.is_dir() else []
    if present:
        say(f"  WaveChat is already in mods/ ({present[0].name}); left as it is")
    else:
        found, why = _companion_for(server, answer.get("companion") or hub + "/dl/latest.json")
        if found is None:
            problem(why)
            say(Out.dim("  put the WaveChat jar for this version in mods/ by hand"))
            complete = False
        else:
            url, digest, version = found
            destination = mods / url.rsplit("/", 1)[-1]
            got, error = download(url, destination, {"sha256": digest}, quiet=True)
            if got is None:
                problem(f"WaveChat {version} did not arrive: {error}")
                complete = False
            elif mod_declares_mc((read_file_meta(destination) or {}).get("mc"), server.mc) is False:
                with contextlib.suppress(OSError):
                    destination.unlink()
                problem(f"the hub's WaveChat says it is not for Minecraft {server.mc}; "
                        "nothing was put in mods/")
                complete = False
            else:
                say(f"{Out.ok('added')}  WaveChat {version} to mods/ (sha256 checked)")
    if complete:
        progress.update(100)
    progress.finish()
    say()
    say("Restart the server and its players are in the community: same chat, same /link, "
        f"and `/chat {name} off` works on the others.")
    # The mod loads when Minecraft starts: `restart` if it is already running
    # (4-nov, real test: the arrow said `w4ve run`, which only answered
    # "already watching"), `run` if not.
    rt = runtime_module()
    running = rt is not None and rt.Client(server.root).connected()
    following = ('w4ve restart' if running else 'w4ve run') if complete else journey_next(server)
    Output().card('Community identity saved', following)
    return 0


def cmd_backup(args, index):
    """Snapshots of this server's configuration, and its world through its own engine."""
    server = need_server(args)
    root = server.root
    action = args.action or "status"
    records = sorted(list_backups(root), key=lambda r: r["created"])

    if action == "status":
        last = records[-1] if records else None
        verified = [r for r in records if r.get("verified")]
        provider, _ = world_provider(server)
        if getattr(args, "json", False):
            emit_json("backup", {"server": root.name, "config": {
                "count": len(records), "last": last and last["id"],
                "last_created": last and last["created"],
                "last_verified": verified[-1]["verified"] if verified else None},
                "world_provider": provider})
            return 0
        if last:
            say(f"config  last snapshot {last['id']}  ({len(last['files'])} files)")
            say(f"        verified: {verified[-1]['verified'] if verified else Out.warn('never')}")
        else:
            say(f"config  {Out.warn('no snapshot yet')}  `w4ve backup now` takes one")
        say(f"world   " + (f"by {provider}, which this server already runs"
                           if provider else
                           Out.warn("no backup plugin here: PrimeBackup is the one we use")))
        return 0

    if action == "list":
        if not records:
            say("no snapshots yet. `w4ve backup now` takes one")
            return 0
        for record in reversed(records):
            mark = Out.ok("verified") if record.get("verified") else Out.dim("not verified")
            say(f"  {record['id']}  {len(record['files']):>3} files  {mark}"
                + (f"  {record['kind']}" if record["kind"] != "manual" else "")
                + (Out.dim(f"  {record['note']}") if record.get("note") else ""))
        return 0

    if action == "now":
        files = config_paths(server)
        say(f"config snapshot: {len(files)} files")
        provider, command = world_provider(server)
        if args.world and not provider:
            problem("no world backup engine here; install PrimeBackup "
                    "(`w4ve install primebackup`) and it does that part")
            return 1
        if args.dry_run:
            for relative in files:
                say(Out.dim(f"  {relative}"))
            if args.world:
                say(f"world: ask {provider} with `{command}`")
            say(Out.dim("dry run, nothing was written"))
            return 0
        record = take_config_snapshot(server, args.note or "")
        ok, problems = verify_backup(root, record)
        if ok:
            record["verified"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            write_backup_record(root, record)
        say(f"{Out.sym('ok') if ok else Out.sym('bad')} {record['id']}"
            + ("  verified" if ok else "  " + "; ".join(problems)))
        for line in record["skipped"]:
            say(Out.warn(f"  skipped {line}"))
        if args.world:
            client, running = server_running_under_guardian(server)
            if not running:
                problem(f"the world backup is {provider}'s job and it runs inside the "
                        f"server: start it with `w4ve run`, or type `{command}` in game")
                return 1
            reply = client.call({"cmd": "send", "text": f"{command} w4ve {args.note or ''}".strip()},
                                timeout=60)
            for line in (reply or {}).get("lines") or []:
                say(Out.dim(f"  {provider}: {line}"))
            say(f"{Out.ok('asked')}  {provider} is making the world backup; "
                f"it says when it is done")
        return 0 if ok else 1

    if action == "verify":
        targets = [r for r in records if not args.id or r["id"] == args.id]
        if not targets:
            problem(f"no snapshot {args.id}" if args.id else "no snapshots yet")
            return 1
        failed = 0
        for record in targets:
            ok, problems = verify_backup(root, record)
            if ok:
                record["verified"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                if not args.dry_run:
                    write_backup_record(root, record)
            failed += not ok
            say(f"  {Out.sym('ok') if ok else Out.sym('bad')} {record['id']}"
                + ("" if ok else "  " + "; ".join(problems[:3])))
        return 1 if failed else 0

    if action == "restore":
        return restore_config(server, records, args)
    problem(f"unknown backup action {action}")
    return 2


def restore_config(server, records, args):
    import tarfile
    root = server.root
    record = next((r for r in records if r["id"] == args.id), None) if args.id else None
    if record is None:
        problem("say which snapshot: `w4ve backup restore <id>` (`w4ve backup list`)")
        return 2
    ok, problems = verify_backup(root, record)
    if not ok:
        problem(f"{record['id']} does not verify, so it is not restored: {problems[0]}")
        return 1
    _, running = server_running_under_guardian(server)
    if running:
        problem("stop the server first (`w4ve stop`): a running server and its "
                "plugins write their config back on the way out")
        return 1
    changes, same = [], 0
    for relative, digest in sorted(record["files"].items()):
        current = root / relative
        if not current.exists():
            changes.append(("create", relative))
        elif sha256_of(current) != digest:
            changes.append(("replace", relative))
        else:
            same += 1
    say(Out.bold(f"Restore {record['id']}"))
    for verb, relative in changes:
        say(f"  {verb:<8} {relative}")
    say(Out.dim(f"  {same} already the same; files not in the snapshot are left alone"))
    if not changes:
        say(f"{Out.sym('ok')} nothing to restore, it is already like that")
        return 0
    say(Out.dim("  what is there now is kept as a snapshot first, so this can be undone"))
    if args.dry_run:
        say(Out.dim("dry run, nothing was written"))
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            problem("not restoring without -y when nobody can be asked")
            return 2
        if not ask("Restore it?", default=False):
            return 0
    before = take_config_snapshot(server, f"before restoring {record['id']}", kind="pre-restore",
                                  keep=(record["id"],))
    archive = backups_dir(root) / record["archive"]
    wanted = {relative for _, relative in changes}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            if member.name not in wanted:
                continue
            target = (root / member.name).resolve()
            # The names were written by us, and they are checked anyway: an
            # archive is never allowed to write outside the server folder.
            if root.resolve() not in target.parents:
                problem(f"{member.name} points outside the server, skipped")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            data = tar.extractfile(member).read()
            temporary = target.with_name(target.name + ".w4ve-restore")
            # 600 from the first byte and never through a link somebody left
            # there: some of these files are secrets (found by review).
            if temporary.is_symlink() or temporary.exists():
                temporary.unlink()
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(temporary, flags, 0o600), "wb") as stream:
                stream.write(data)
            os.chmod(temporary, member.mode & 0o777 or 0o644)
            os.replace(temporary, target)
    bad = [relative for relative in wanted
           if sha256_of(root / relative) != record["files"][relative]]
    if bad:
        problem(f"{len(bad)} files do not match after restoring: {', '.join(bad[:3])}")
        return 1
    say(f"{Out.sym('ok')} restored {len(wanted)} files from {record['id']}")
    say(Out.dim(f"    undo: w4ve backup restore {before['id']}"))
    return 0


def cmd_plugins(args, index):
    """What MCDR plugins this server has, and what is wrong with them.

    With no action, nothing here runs a plugin: it reads what each one
    declares. That is the point, because the answer to "why is this plugin not
    loading" should not require loading it.

    With an action, it is the opposite: it talks to the guardian that is
    already running them, so `w4ve plugins reload here` is the same command as
    typing `!!w4ve plugin reload here` in game, and answers in the terminal.
    """
    if getattr(args, "action", None):
        return live_plugins(args)
    mcdr = mcdr_module()
    if mcdr is None:
        problem("this w4ve cannot read MCDR plugins (the mcdr package is missing)")
        return 2
    # ⚠️ Works with no w4ve.toml, on purpose, and `preflight` works the same
    # way for the same reason. The honest moment to ask "will my plugins run
    # under this?" is while MCDR is still the thing running, before anything
    # has been converted. A check that demands you convert first is a check
    # that arrives after the decision it was supposed to inform.
    server = Server.find(args.dir) or _rootlike(Path(args.dir or ".").resolve())
    folder = Path(server.root) / (args.folder or "plugins")
    # Which Python the plugins will really run under. A server with its own
    # virtualenv is the normal case, and asking this one instead reports as
    # missing whatever is installed over there. Guessed from the folder when
    # nobody says, because that guess is right nearly every time.
    chosen = getattr(args, "python", None) or guess_interpreter(server.root)
    if chosen:
        try:
            from mcdr import requirements as _requirements
            _requirements.use_interpreter(chosen)
            if chosen != sys.executable:
                say(Out.dim(f"asking {chosen} what is installed"))
        except ImportError:
            pass
    if not folder.is_dir():
        problem(f"{folder} is not there")
        note("MCDR keeps plugins in `plugins/` at the root of the server")
        return 1

    if args.load:
        return load_plugins(server, folder)

    found = mcdr.report(folder)
    plugins = found["plugins"]
    if not plugins:
        say(f"no MCDR plugins in {folder}")
        return 0

    width = max(len(p.id or p.path.name) for p in plugins)
    for plugin in sorted(plugins, key=lambda p: (p.id or p.path.name)):
        label = (plugin.id or Out.dim("?")).ljust(width)
        bits = [plugin.version or Out.dim("no version")]
        if plugin.problems:
            bits.append(Out.bad(plugin.problems[0]))
        else:
            # Only what is actually missing. Printing every dependency made a
            # plugin whose dependency was sitting right there in the same list
            # read as broken, which is the opposite of what this command is for.
            here = {p.id for p in plugins if p.id}
            absent = sorted(d for d in plugin.dependencies if d not in here)
            if absent:
                bits.append(Out.bad("needs " + ", ".join(absent)))
        say(f"  {label}  {'  '.join(bits)}  {Out.dim(plugin.path.name)}")

    say()
    report_requirements(plugins)
    if found["order"]:
        say(Out.dim("load order: " + " ".join(p.id for p in found["order"])))
    real = [p for p in found["problems"]
            if not any(p.startswith(x.path.name + ":") for x in plugins)]
    for line in real:
        problem(line)
    say()
    say(f"{len(plugins)} plugin{'s' if len(plugins) != 1 else ''}, "
        f"{len(found['problems'])} problem{'s' if len(found['problems']) != 1 else ''}")
    return 1 if found["problems"] else 0


def report_requirements(plugins):
    """What these plugins need from pip that is not installed here.

    Declared and checked, never installed: W4VE does not run pip at anybody.
    It is here because the alternative is finding out one crash at a time on
    the day of the cutover, and because a plugin can load fine and still be
    missing something it only imports when somebody uses it. DayCountNBT does
    exactly that: it loads without `nbtlib` and dies the first time a player
    types `!!day`.
    """
    try:
        from mcdr import requirements
    except ImportError:
        return []

    wanted = {}
    for plugin in plugins:
        for name in requirements.missing(plugin):
            wanted.setdefault(name, []).append(plugin.id or plugin.path.name)
    if not wanted:
        return []
    say(Out.dim("not installed, and some plugin asked for it:"))
    width = max(len(name) for name in wanted)
    for name in sorted(wanted, key=str.lower):
        say(f"  {name.ljust(width)}  {Out.dim(', '.join(sorted(wanted[name])))}")
    say()
    say(Out.dim("  " + requirements.install_line(wanted)))
    say()
    return sorted(wanted)


def live_plugins(args):
    """Act on the plugins of a server that is running right now."""
    action = args.action
    if action not in LIVE_PLUGIN_ACTIONS:
        problem(f"no such action {action!r}")
        note("try: " + ", ".join(sorted(LIVE_PLUGIN_ACTIONS)))
        return 2
    template, wants = LIVE_PLUGIN_ACTIONS[action]
    if wants and not args.target:
        problem(f"say {wants}: w4ve plugins {action} <name>")
        return 2

    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    client = rt.Client(server.root)
    if not client.connected():
        problem("no guardian is running this server, so nothing is loaded")
        note("`w4ve plugins --load` rehearses the same thing without a server")
        return 1

    command = template % args.target if wants else template
    reply = client.call({"cmd": "send", "process": "server", "text": command})
    for line in reply.get("lines") or []:
        say("  " + line)
    if not reply.get("ok"):
        problem(reply.get("message") or reply.get("error") or "no answer")
        return 1
    if not reply.get("lines"):
        # The guardian took it but the plugins said nothing, which usually
        # means this w4ve has no compatibility layer loaded over there.
        note("the guardian sent it to the server instead: this server's "
             "plugins are not loaded by w4ve")
    return 0


def load_plugins(server, folder):
    """Actually load them, which is the only honest answer to "does it work".

    Reading a plugin says what it declares; loading it says whether it runs.
    This is the rehearsal for a cutover: it happens with the server untouched,
    so a plugin that will not work under W4VE is known before anything moves.
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from mcdr.host import Host
    except ImportError as exc:
        problem(f"this w4ve cannot run MCDR plugins ({exc})")
        return 2

    lines = []
    host = Host(server.root, plugins_dir=folder, server=None,
                on_output=lines.append)
    host.load_all()

    if host.loaded:
        width = max(len(pid) for pid in host.loaded)
        for pid in sorted(host.loaded):
            entry = host.loaded[pid]
            events = [e for e in ("on_info", "on_player_joined", "on_player_left",
                                  "on_server_startup", "on_server_stop")
                      if entry.handler(e)]
            say(f"  {Out.ok('loaded')}  {pid.ljust(width)}  "
                f"{entry.plugin.version}  "
                + Out.dim(", ".join(events) if events else "no events"))
    for line in lines:
        if "ERROR" in line or "WARN" in line:
            say(Out.dim("    " + line))
    say()
    for line in host.problems:
        problem(line)
    say()
    try:
        from mcdr import loader as _loader

        report_requirements(_loader.discover(folder))
    except ImportError:
        pass
    say(f"{len(host.loaded)} loaded, {len(host.problems)} "
        f"problem{'s' if len(host.problems) != 1 else ''}")
    note("this was a rehearsal: nothing was connected to the server")
    return 1 if host.problems else 0


def runtime_module():
    """The guardian, if this copy of w4ve ships it (RFC-0001).

    The catalog side of w4ve has to keep working on a machine where only
    `w4ve.py` was downloaded, so the runtime is an optional import instead of
    a hard dependency.
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import runtime
        return runtime
    except ImportError:
        return None


def need_runtime():
    module = runtime_module()
    if module is None:
        problem("this w4ve has no runtime next to it (runtime.py is missing)")
    return module


def owner_of(server, section, name):
    """Which piece put this block in w4ve.toml, from what install wrote down."""
    key = {"services": "services", "timer": "timers"}.get(section, section)
    for pid, entry in (server.state.get("pieces") or {}).items():
        if name in (entry.get(key) or []):
            return pid
    return ""


def answers_for(server, pid):
    """(settings, secrets) for a piece, or two empty dicts."""
    if not pid:
        return {}, {}
    return server.plain_settings(pid), server.secrets_of(pid)


def with_answers(server, pid, fields):
    """Expand `${setting:x}` and `${secret:y}`, and hand the rest over as env.

    The environment is why a package almost never needs a config template: a
    service reads `W4VE_PUBLIC_URL` and that is the end of it. The expansion is
    for the cases that cannot be an environment variable, like a port inside a
    command line.
    """
    module = settings_module()
    if module is None or not pid:
        return fields, {}
    settings, secrets = answers_for(server, pid)
    expanded = module.expand(fields, settings, secrets)
    return expanded, module.environment_for(pid, settings, secrets)


def runtime_pieces(server, rt):
    """Turn w4ve.toml into a guardian: one server, its services, its upkeep."""
    game_dir = server.root / server.game_dir
    command = rt.server_command(server.config, server.root, server.game_dir)
    guardian = rt.Guardian(server.root, server.config)
    section = server.config.get("server", {})
    module = settings_module()
    if command:
        guardian.add_server(
            command, game_dir,
            flavor=section.get("flavor"),
            stop_grace=int(section.get("stop_grace") or rt.STOP_GRACE),
            restart=section.get("restart_policy") or "on-failure",
            watches=rt.watches_from(server.config))
    for service in rt.services_from(server.config):
        why = register_service(server, rt, guardian, service, module)
        if why:
            problem(why)
            pid = owner_of(server, "services", service["name"])
            if "not configured" in why and pid:
                note(f"  run `w4ve configure {pid}`")
    guardian.reloader = lambda restart=(): reload_services(server.root, rt, guardian, restart)
    for timer in rt.timers_from(server.config):
        pid = owner_of(server, "timer", timer["name"])
        timer, answers = with_answers(server, pid, timer)
        environment = dict(answers)
        environment.update(timer.get("env") or {})
        guardian.add_timer(timer["name"], timer["command"], timer["every"],
                           cwd=timer["cwd"], env=environment,
                           why=timer.get("why", ""))
    for area in rt.storage_from(server.config):
        guardian.add_storage(area["name"], area["dir"], quota=area.get("quota"),
                             keep=area.get("keep"), by=area.get("by", "mtime"),
                             why=area.get("why", ""))
    apply_schedule(server, rt, guardian)
    return guardian, command


def apply_schedule(server, rt, guardian):
    """`[schedule]` in w4ve.toml to the guardian. Says so when an hour does not parse."""
    if not hasattr(guardian, "set_restart_schedule"):
        return
    times, bad = rt.restart_times_from(server.config)
    for entry in bad:
        problem(f'[schedule] restart = "{entry}" is not an hour like "05:00"; ignored')
    current = getattr(guardian, "restart_schedule", None)
    if current and current.get("times") == ["%02d:%02d" % t for t in times]:
        return
    guardian.set_restart_schedule(times)


def register_service(server, rt, guardian, service, module=None):
    """Hand one `[services.x]` block to the guardian. Returns why not, or None."""
    pid = owner_of(server, "services", service["name"])
    service, answers = with_answers(server, pid, service)
    environment = dict(answers)
    environment.update(service.get("env") or {})
    binding = (server.state["pieces"].get(pid) or {}).get("pairing") if pid else None
    if binding and service.get("w4ve_api") == "identity":
        from pairing import contained, declaration
        try:
            spec = declaration(binding)
            environment["W4VE_PAIRING_CONFIG"] = str(contained(server.root, spec["consumer_config"]))
        except ValueError as exc:
            return f"{service['name']} pairing is invalid: {exc}"
    if module:
        still = module.unresolved([service["command"], environment])
        if still:
            # Refusing to start beats starting with an empty token: the
            # first failure says the word `secret`, the second says
            # nothing anybody can read.
            return f"{service['name']} is not configured: {', '.join(sorted(set(still)))}"
    try:
        guardian.add_service(service["name"], service["command"],
                             server.root / service["cwd"], service["restart"],
                             health=service.get("health"),
                             health_every=service.get("health_every", 30),
                             env=environment,
                             mcdr=service.get("mcdr", False),
                             w4ve_api=service.get("w4ve_api"),
                             w4ve_events=service.get("w4ve_events"),
                             stop_grace=service.get("stop_grace", rt.SERVICE_GRACE),
                             after=service.get("after") or ())
    except (ValueError, OSError) as exc:
        return f"{service['name']} could not be configured: {exc}"
    return None


def reload_services(root, rt, guardian, restart=()):
    """Inside a running guardian: make its services match w4ve.toml again.

    New ones are registered and started, gone ones stopped, changed ones that
    are not running replaced (a running one keeps going until it is restarted,
    so a reload never takes a working chat down). Runs in the guardian process,
    called through its API by `install`, `configure`, `prepare` and `start`.
    """
    server = Server(root)
    guardian.config = server.config
    apply_schedule(server, rt, guardian)
    module = settings_module()
    wanted = {s["name"]: s for s in rt.services_from(server.config)}
    started, skipped, removed = [], {}, []
    needs_api_before = bool(guardian.identity_services or guardian.event_services)
    for name in [n for n in guardian.watched if n != "server" and n not in wanted]:
        proc = guardian.watched.pop(name)
        with contextlib.suppress(Exception):
            proc.stop()
        removed.append(name)
    restarted = []
    for name, service in wanted.items():
        current = guardian.watched.get(name)
        if current is not None:
            running = current.state in ("starting", "running")
            if running and name in restart:
                # Its piece was just installed, updated or configured: the
                # running process has the old code or the old settings.
                current.stop()
                restarted.append(name)
            elif running or list(current.command) == list(with_answers(
                    server, owner_of(server, "services", name), service)[0]["command"]):
                continue
        why = register_service(server, rt, guardian, service, module)
        if why:
            skipped[name] = why
            continue
        if (guardian.identity_services or guardian.event_services) and (
                guardian.api is None or not needs_api_before):
            # The local API only started with the guardian, and only if a
            # service wanted it then: a hub installed later found "W4VE
            # identity service unavailable" and never became ready (4-nov).
            guardian.stop_api()
            guardian.start_api()
            needs_api_before = True
        ok, message = guardian.watched[name].start()
        if ok:
            (started if name not in restarted else []).append(name)
        else:
            skipped[name] = message
    if (guardian.identity_services or guardian.event_services) and guardian.api is None:
        guardian.start_api()  # a service that needs it is already running without it
    guardian.snapshot()
    return {"ok": True, "started": started, "skipped": skipped, "removed": removed,
            "restarted": [n for n in restarted if n not in skipped]}


def service_execution(server, name, command, python_module=None, *, issue_tokens=True):
    """Resolve one service's executable, settings, pairing, SDK and exact grants."""
    raw = (server.config.get('services') or {}).get(name)
    if not isinstance(raw, dict):
        raise ValueError('existing service required')
    pid = owner_of(server, 'services', name)
    service, answers = with_answers(server, pid, {**raw, 'name': name})
    if python_module:
        original = service.get('command')
        if (not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.]{0,127}', python_module)
                or not isinstance(original, list) or len(original) < 2 or original[1] != '-m'):
            raise ValueError('module maintenance requires a configured Python module service')
        command = [original[0], '-m', python_module, *command]
    environment = {**answers, **(service.get('env') or {})}
    binding = (server.state['pieces'].get(pid) or {}).get('pairing') if pid else None
    if binding and service.get('w4ve_api') == 'identity':
        from pairing import contained, declaration
        environment['W4VE_PAIRING_CONFIG'] = str(contained(server.root, declaration(binding)['consumer_config']))
    module = settings_module()
    if module and module.unresolved([environment, command]):
        raise ValueError('service settings are incomplete')
    from api import service_environment
    environment = service_environment(server.root, server.config, name, env=environment,
        w4ve_api=service.get('w4ve_api'), w4ve_events=service.get('w4ve_events'),
        game_dir=server.root / server.game_dir, issue_tokens=issue_tokens)
    if service.get('mcdr'):
        compat = Path(__file__).resolve().parent / 'compat'
        if not (compat / 'mcdreforged/__init__.py').is_file():
            raise ValueError('MCDR compatibility package is missing')
        environment['PYTHONPATH'] = str(compat) + os.pathsep + environment.get('PYTHONPATH', '')
    inherited = {key: value for key, value in os.environ.items() if not key.startswith('W4VE_')}
    inherited.update(environment)
    return command, server.root / service.get('cwd', '.'), inherited


def diagnose_service(server, name, raw, *, timeout=10):
    """Declared installed code, bounded wait, static output and existing grants.
    The diagnostic's JSON is interpreted, never printed alongside credentials.
    """
    try:
        import package
        spec = raw['diagnostic']
        if package.diagnostic_problems(spec):
            return 'invalid declaration'
        owner = owner_of(server, 'services', name)
        service, answers = with_answers(server, owner, raw)
        env = {**answers, **(service.get('env') or {})}
        condition = spec.get('when_env')
        if condition and str(env.get(condition, '')).strip().lower() in ('', 'false', '0', 'no', 'off'):
            return 'disabled'
        command, cwd, environment = service_execution(server, name, spec.get('args', []),
            spec['python_module'], issue_tokens=False)
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(command, cwd=cwd, env=environment, stdout=output,
                stderr=subprocess.DEVNULL, timeout=timeout)
            output.seek(0)
            data = output.read(16385)
        if result.returncode or len(data) > 16384:
            return 'unavailable'
        payload = json.loads(data)
        if not isinstance(payload, dict) or payload.get('ok') is not True:
            return 'unavailable'
        health = payload.get('result')
        if not isinstance(health, dict) or type(health.get('healthy')) is not bool:
            return 'invalid response'
        return 'healthy' if health['healthy'] else 'requires attention'
    except subprocess.TimeoutExpired:
        return 'timed out'
    except (OSError, ValueError, TypeError, KeyError, ImportError, AttributeError):
        return 'unavailable'


def cmd_exec_service(args, index):
    """One local maintenance command, with exactly the installed service grants.
    Does not start/restart the guardian or accept credentials on the command line.
    """
    server = need_server(args)
    raw = (server.config.get('services') or {}).get(args.service)
    command = list(args.command)
    if command[:1] == ['--']:
        command = command[1:]
    if not isinstance(raw, dict) or (not command and not args.python_module):
        problem('use an existing service name and a command after --')
        return 1
    if args.dry_run:
        say('would run one command with the declared service environment; no processes or credentials changed')
        return 0
    try:
        command, cwd, environment = service_execution(server, args.service, command, args.python_module)
        return subprocess.run(command, cwd=cwd, env=environment).returncode
    except (ValueError, OSError, ImportError, AttributeError):
        # Do not echo expanded settings, commands or exception text: they can
        # contain credentials. The child owns its domain-specific diagnostics.
        problem('service maintenance could not start; check its settings, runtime SDK and executable')
        return 1


def cmd_prepare(args, index):
    import serviceprep
    server = need_server(args)
    options = {'python': args.python, 'include': args.include,
               'wheelhouse': args.wheelhouse, 'no_index': args.no_index}
    try:
        planned = serviceprep.plan(server, args.service, **options)
        say(f"prepare {args.service}: isolated Python environment")
        say('  packages: ' + ', '.join(planned['requirements']))
        say('  extras: ' + (', '.join(planned['extras']) or 'none'))
        if args.dry_run:
            say('dry run; no environment, settings, packages or credentials changed')
            return 0
        # Asked for by name, so Enter means yes (4-nov: Enter said no, nothing
        # happened, and the arrow sent the admin back here).
        if not (args.yes or ask('Prepare it now?', default=True)):
            say(Out.dim('    nothing changed'))
            Output().then(None)
            return 0
        serviceprep.prepare(server, args.service, **options)
        say(f"{Out.sym('ok')} {args.service}: its Python environment is ready")
        if not getattr(args, 'nested', False):
            finish_change(Server(server.root), None)
        return 0
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        # 4-nov: serviceprep knew the cause (no python3-venv) and this line
        # swallowed it into "check the declared packages...".
        why = str(exc) if isinstance(exc, ValueError) else f'{type(exc).__name__}: {exc}'
        problem(f"{args.service} could not be prepared: {why}")
        if 'python3-venv' in why:
            # One line that fixes it and tries again, pasteable as it is. With
            # `apt update` first: a fresh machine or container has no package
            # lists yet and answers "no installation candidate" (4-nov).
            Output().then(f'sudo apt update && sudo apt install python3-venv && w4ve prepare {args.service} --yes')
        else:
            say(Out.dim('  Nothing was changed; the service keeps the environment it had.'))
            Output().then(f'w4ve prepare {args.service}')
        return 1


def cmd_source(args, index):
    import sourceprep
    import zipfile
    server = need_server(args)
    if args.action == 'status':
        policy = server.config.get('bridge') or {}
        if not isinstance(policy, dict):
            problem('source policy is invalid; preserve the configuration for review')
            return 1
        print(json.dumps({'enabled': policy.get('enabled') is True, 'chat': policy.get('chat') is True,
            'retention': policy.get('retention', 300), 'game': str((server.root / server.game_dir).resolve())}))
        return 0
    options = {'bridge': args.bridge_file, 'fabric_api': args.fabric_api, 'chat': args.chat, 'retention': args.retention, 'java': args.java}
    try:
        planned = sourceprep.plan(server, **options)
        say('prepare local Fabric source; public chat capture: ' + ('on' if planned['chat'] else 'off'))
        for item in planned['artifacts']:
            say(f"  {item['id']} {item['version']}: " + ('reuse identical installed jar' if item['reuse'] else 'install reviewed jar'))
        if args.dry_run:
            say('dry run; no mods, source policy, descriptors or credentials changed')
            return 0
        if not (args.yes or ask('prepare these source artifacts and this capture policy?', default=False)):
            return 0
        sourceprep.prepare(server, **options)
        say('source prepared; review/restart the game with the guardian to activate it; no process was restarted')
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        problem(f'source preparation refused: {exc}; nothing was restarted')
        return 1


def busy_port(server):
    """Why Minecraft cannot start here, if its port is taken by something else."""
    rt = runtime_module()
    if rt is not None and rt.Client(server.root).connected():
        game = next((p for p in rt.Client(server.root).call({'cmd': 'status'}).get('processes', [])
                     if p['name'] == 'server'), {})
        if game.get('state') in ('running', 'starting'):
            return None  # it is ours
    _, port, _ = connection_address(server)
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # Like a server binding it: a port with only closing connections
        # (TIME_WAIT, right after a stop) is free; one with a listener is not.
        if os.name == 'posix':
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(('0.0.0.0', int(port)))
    except OSError:
        return (f"port {port} is already in use, maybe by another server on this machine; "
                f"change server-port in server.properties or stop the other one")
    except ValueError:
        return None
    finally:
        probe.close()
    return None


def in_container():
    """Docker, Podman and friends: the address this process sees is not the players'."""
    if Path('/.dockerenv').exists() or Path('/run/.containerenv').exists():
        return True
    with contextlib.suppress(OSError):
        cgroup = Path('/proc/1/cgroup').read_text(encoding='utf-8', errors='replace')
        return any(word in cgroup for word in ('docker', 'containerd', 'kubepods', 'libpod'))
    return False


def connection_address(server):
    """(address, port, inside_a_container) for the players, as well as we can know it."""
    properties = {}
    try:
        for line in (server.root / server.game_dir / 'server.properties').read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                key, value = line.split('=', 1)
                properties[key.strip()] = value.strip()
    except OSError:
        pass
    port = properties.get('server-port') or '25565'
    address = properties.get('server-ip') or ''
    if not address:
        try:
            address = socket.gethostbyname(socket.gethostname())
        except OSError:
            address = '127.0.0.1'
    if ':' in address:
        address = '[' + address + ']'
    return address, port, in_container()


def show_connection(server, foreground=True):
    address, port, inside = connection_address(server)
    if inside:
        # 4-nov: "Connect to 172.17.0.2:25565" is the container's own address,
        # which nobody outside can reach. Say what is true instead.
        say(Output().mark('ok', f"Minecraft is ready on port {port}."))
        say("  It runs in a container: players use this machine's public address "
            "and the port mapped to it.")
    else:
        say(Output().mark('ok', f"Minecraft is ready. Connect to {address}:{port}"))
        if ipaddress_is_private(address):
            say(Out.dim('  That address works on this network; from the internet, '
                        'players use your public address.'))
    if foreground:
        say(Out.dim('Ctrl+C saves and stops the server.'))


def ipaddress_is_private(address):
    import ipaddress
    with contextlib.suppress(ValueError):
        return ipaddress.ip_address(address.strip('[]')).is_private
    return False


def cmd_run(args, index):
    """Own the server in the foreground, which is what a container wants."""
    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    guardian, command = runtime_pieces(server, rt)
    if not command:
        # A folder with no Minecraft in it is a real case, and it is the one a
        # shared piece needs: a hub that serves a whole network of servers runs
        # on a machine of its own, with services and timers and no world.
        if guardian.watched or guardian.timers:
            note("no Minecraft server here: running the services and timers "
                 "on their own")
        else:
            problem("w4ve.toml does not say how to start this server")
            note('add `start = "java -Xms4G -Xmx4G -jar fabric-server-launch.jar nogui"` '
                 "under [server]")
            return 2
    if command and not args.no_start:
        taken = busy_port(server)
        if taken:
            # Said before starting, not as "Minecraft stopped while starting"
            # with the reason buried in a log (4-nov).
            problem(taken)
            return 1
    # A person at a terminal gets it back; Docker, systemd and scripts have no
    # terminal and keep the guardian in the foreground, as they always did.
    interactive = sys.stdin.isatty() and sys.stdout.isatty() and os.name == 'posix'
    if args.take_over and interactive and not getattr(args, 'here', False) and not args.quiet:
        return take_over_in_background(server, rt, args)
    if getattr(args, 'background', False) or (
            interactive and not getattr(args, 'here', False) and not args.take_over and not args.quiet):
        return run_in_background(server, rt, args)
    guardian.echo = not args.quiet
    guardian.exit_with_server = getattr(args, 'exit_with_server', False)
    if not args.quiet:
        def ready_notice():
            show_connection(server)
            # Services may bind after Minecraft. Poll in this worker, never
            # in the console reader; then show their observed readiness.
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and any(p.ready is not True for name, p in guardian.watched.items() if name != 'server'):
                if guardian.stopping.wait(.5):
                    return
            show_status_board(Server(server.root), processes=[p.status() for p in guardian.watched.values()], guardian=True)
            progress = Progress('Readiness checked', 3, 3)
            progress.update(100)
            progress.finish()
        guardian.on_server_ready = ready_notice
    say(Out.dim(f"guardian for {server.root.name}, Ctrl-C stops the server"
                + (" (`w4ve run` alone gives the terminal back)" if interactive else "")))
    progress = Progress('Starting the guardian', 1, 3)
    progress.update(0)
    progress.finish()

    def console():
        # Whatever the operator types goes to the server, exactly like the
        # console they are used to, except `!!commands`: those are the
        # plugins', as they were under MCDR. Without this, a panel (whose
        # console IS this stdin) sent `!!pb` to Minecraft and got "Unknown
        # command" (found under wings, 7-dic). Same rule as the socket's `send`.
        for line in sys.stdin:
            if line.strip() in ("stop", "/stop") and guardian.watched.get("server"):
                # An operator stopping Minecraft is a stop, not a crash to restart.
                guardian.watched["server"].asked_to_stop = True
            if line.strip().startswith("!!"):
                claimed, lines = guardian.plugins_console(line)
                if claimed:
                    # With the echo on, every answer already reached this console through the
                    # plugin host's broadcast; printing `lines` again showed everything twice
                    # (seen on the real `plugins` server under wings, 9-dic).
                    if not guardian.echo:
                        for answer in lines:
                            say(answer)
                    continue
            proc = guardian.watched.get("server")
            if proc:
                proc.send(line)

    threading.Thread(target=console, daemon=True).start()
    code, message = guardian.run(start_now=not args.no_start,
                                 take_over=args.take_over)
    if not code:
        say(message)
        Output().card('Guardian stopped', 'w4ve run')
    else:
        problem(message)
        if '`w4ve ' not in message:
            Output().next('w4ve doctor')
    return code


def take_over_in_background(server, rt, args, wait=60):
    """`w4ve run --take-over` at a terminal: the new guardian gets its own session too.

    20-dic, banco: in the foreground the new guardian lived as long as the
    terminal, so closing the SSH session after an upgrade took the world with
    it. Like `run`, it now moves to its own session and the terminal comes
    back once it holds the server, or with the reason it could not.
    """
    if os.name != 'posix':
        problem('--take-over needs Linux or macOS')
        return 2
    client = rt.Client(server.root)
    if not client.connected():
        say("No guardian is running here, so there is nothing to take over.")
        Output().then('w4ve run')
        return 0
    before = client.call({'cmd': 'ping'}).get('guardian_pid')
    logs = server.root / 'w4ve' / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / 'guardian.log'
    marker = time.strftime('--- w4ve run --take-over, %Y-%m-%d %H:%M:%S ---')
    argv = [sys.executable, str(Path(__file__).resolve()), '--dir', str(server.root), 'run', '--quiet', '--take-over']
    with open(log_path, 'ab') as log:
        log.write(('\n' + marker + '\n').encode())
        log.flush()
        child = subprocess.Popen(argv, cwd=server.root, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
    progress = Progress('Handing the server to the new guardian', 1, 1)
    deadline = time.monotonic() + wait
    while True:
        if child.poll() is not None:
            progress.finish()
            said = []
            with contextlib.suppress(OSError):
                text = log_path.read_text(encoding='utf-8', errors='replace')
                said = [plain(l).strip() for l in text.split(marker, 1)[-1].splitlines() if plain(l).strip()]
            # The child wraps its message for a terminal: take the whole
            # paragraph, up to its arrow, not only its first line.
            start = next((i for i in range(len(said) - 1, -1, -1)
                          if said[i].startswith('✗') or said[i].startswith('error:')), None)
            if start is None:
                reason = said[-1] if said else 'the new guardian stopped right after starting'
            else:
                block = []
                for line in said[start:]:
                    if line.startswith('→'):
                        break
                    block.append(line)
                reason = ' '.join(block).lstrip('✗').replace('error:', '', 1).strip()
            problem(' '.join(reason.split()))
            return 1
        now = client.call({'cmd': 'ping'}).get('guardian_pid') if client.connected() else None
        if now and now == child.pid and now != before:
            progress.update(100)
            progress.finish()
            say(f"{Out.sym('ok')} W4VE {VERSION} holds the server now; Minecraft never stopped")
            Output().then('w4ve status')
            return 0
        if time.monotonic() > deadline:
            progress.finish()
            problem(f'the handover did not finish within {wait} s; `w4ve status` shows who holds the server')
            return 1
        time.sleep(.3)


def run_in_background(server, rt, args, wait=300):
    """`w4ve run`, but the terminal comes back once Minecraft is up.

    On 2-nov the admin needed three terminals because `run` keeps the one it
    starts in. The guardian is the same one `run` starts; it only moves to its
    own session, with its output in w4ve/logs/guardian.log.
    """
    if os.name != 'posix':
        problem('--background needs Linux or macOS; keep `w4ve run` open in its own terminal')
        return 2
    client = rt.Client(server.root)
    if client.connected():
        say(f"{Out.sym('ok')} W4VE is already watching this server.")
        Output().then('w4ve status')
        return 0
    logs = server.root / 'w4ve' / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / 'guardian.log'
    argv = [sys.executable, str(Path(__file__).resolve()), '--dir', str(server.root), 'run', '--quiet']
    if args.no_start:
        argv.append('--no-start')
    with open(log_path, 'ab') as log:
        log.write(time.strftime('\n--- w4ve run --background, %Y-%m-%d %H:%M:%S ---\n').encode())
        log.flush()
        child = subprocess.Popen(argv, cwd=server.root, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
    shown = '~' + str(log_path)[len(str(Path.home())):] if str(log_path).startswith(str(Path.home()) + os.sep) else str(log_path)

    def gave_up(what):
        problem(what)
        with contextlib.suppress(OSError):
            for line in log_path.read_text(encoding='utf-8', errors='replace').splitlines()[-6:]:
                say(Out.dim('  ' + plain(line)))
        say(Out.dim(f'  Full detail: {shown}'))
        Output().next('w4ve doctor')
        return 1

    progress = Progress('Starting the guardian in the background', 1, 2)
    deadline = time.monotonic() + 20
    while not client.connected():
        if child.poll() is not None:
            progress.finish()
            return gave_up('the guardian stopped right after starting')
        if time.monotonic() > deadline:
            progress.finish()
            return gave_up('the guardian did not answer within 20 s')
        time.sleep(.3)
    progress.update(100)
    progress.finish()
    if not args.no_start:
        progress = Progress('Starting Minecraft', 2, 2)
        started = time.monotonic()
        seen_starting = False
        try:
            while True:
                if child.poll() is not None:
                    progress.finish()
                    return gave_up('the guardian stopped before Minecraft was up')
                reply = client.call({'cmd': 'status'})
                proc = next((p for p in reply.get('processes', []) if p['name'] == 'server'), None)
                if proc is None or proc.get('ready') is True:
                    break
                seen_starting = seen_starting or proc.get('state') == 'starting'
                # A crash is the guardian's to retry; giving up, or a start
                # that ended in "stopped" (no java, say), is final.
                if proc.get('give_up') or (seen_starting and proc.get('state') in ('stopped', 'killed')):
                    progress.finish()
                    return gave_up('Minecraft stopped while starting')
                if time.monotonic() - started > wait:
                    progress.finish()
                    note(f'Minecraft is still starting after {wait // 60} minutes; it keeps going in the background.')
                    break
                progress.update(detail=f'{int(time.monotonic() - started)} s')
                time.sleep(1)
        except KeyboardInterrupt:
            progress.finish()
            say(Out.dim('Stopped waiting; Minecraft keeps starting in the background.'))
        else:
            progress.update(100)
            progress.finish()
            show_connection(server, foreground=False)
    fresh = Server(server.root)
    rows = show_status_board(fresh, rt=rt)
    say(Out.dim(f'`w4ve console` opens the console; `w4ve stop --guardian` turns everything off. '
                f'Guardian output: {shown}'))
    following = journey_next(fresh, rows)
    if following is None:
        show_all_good(fresh)
    Output().then(following)
    return 0


def cmd_start(args, index):
    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    client = rt.Client(server.root)
    if not client.connected():
        problem("W4VE is not running here yet")
        Output().then('w4ve run')
        return 1
    reply = client.call({"cmd": "start", "process": args.process})
    if not reply.get("ok") and "no process called" in str(reply.get("error")):
        # Installed after the guardian started (4-nov): it learns about it now.
        reload_guardian(server, client, quiet=True)
        reply = client.call({"cmd": "start", "process": args.process})
    if not reply.get("ok"):
        problem(reply.get("error") or reply.get("message"))
        return 1
    say(f"{Out.sym('ok')} {reply['message']}")
    return 0


def cmd_btw(args, index):
    server = need_server(args)
    add_note(server.root, " ".join(args.text))
    say(f"{Out.sym('ok')} noted in w4ve/notes.md")
    Output().then(None)
    return 0


def cmd_restart(args, index):
    """Minecraft down and up again through the guardian; what waited for it loads."""
    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    client = rt.Client(server.root)
    if not client.connected():
        say("W4VE is not running here, so there is nothing to restart.")
        Output().then('w4ve run')
        return 0
    progress = Progress('Saving and stopping Minecraft', 1, 2)
    stopped = client.call({"cmd": "stop", "grace": args.grace}, timeout=args.grace + 60)
    progress.finish()
    if not stopped.get("ok") and 'not running' not in str(stopped.get('message') or stopped.get('error')):
        problem(stopped.get("error") or stopped.get("message"))
        return 1
    # w4ve.toml may have changed (a piece installed since): read it again first.
    reload_guardian(server, client, quiet=True)
    started = client.call({"cmd": "start"}, timeout=60)
    if not started.get("ok"):
        problem(started.get("error") or started.get("message"))
        return 1
    progress = Progress('Starting Minecraft', 2, 2)
    began = time.monotonic()
    while time.monotonic() - began < 300:
        game = next((p for p in client.call({'cmd': 'status'}).get('processes', [])
                     if p['name'] == 'server'), None)
        if game is None or game.get('ready') is True or game.get('give_up'):
            break
        progress.update(detail=f'{int(time.monotonic() - began)} s')
        time.sleep(1)
    progress.finish()
    fresh = Server(server.root)
    rows = show_status_board(fresh, rt=rt)
    following = journey_next(fresh, rows)
    if following is None:
        show_all_good(fresh)
    Output().then(following)
    return 0


def reload_guardian(server, client, quiet=False, restart=()):
    """Tell a running guardian that w4ve.toml changed: new services start, gone ones stop."""
    if not client.connected():
        return None
    reply = client.call({"cmd": "reload", "restart": list(restart)}, timeout=180)
    if not reply.get("ok"):
        if not quiet:
            note(f"W4VE could not load the new services yet: {reply.get('error') or reply.get('message')}")
        return reply
    for name in reply.get("started", []):
        say(f"{Out.sym('ok')} {name} started")
    for name in reply.get("restarted", []):
        say(f"{Out.sym('ok')} {name} restarted with the new version and settings")
    for name, why in (reply.get("skipped") or {}).items():
        say(Out.warn(f"{name} not started: {why}"))
    for name in reply.get("removed", []):
        say(Out.dim(f"  {name} stopped (no longer in w4ve.toml)"))
    return reply


def cmd_schedule(args, index):
    """What `[schedule]` says, and what the running guardian did with it last time."""
    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    times, bad = rt.restart_times_from(server.config)
    for entry in bad:
        problem(f'[schedule] restart = "{entry}" is not an hour like "05:00"; ignored')
    if not times:
        say("No scheduled restart. Minecraft restarts only when you ask.")
        note('To restart it every day at 5 in the morning when nobody is on, add to w4ve.toml:')
        say('  [schedule]')
        say('  restart = "05:00"')
        return 0
    hours = ", ".join("%02d:%02d" % t for t in times)
    say(f"Restart at {hours} (this machine's time), only if nobody is on.")
    say(Out.dim("  With people on it lets that day go: no warnings, no kicking anyone."))
    client = rt.Client(server.root)
    if not client.connected():
        note("W4VE is not running here, so nothing will happen until `w4ve run`.")
        return 0
    plan = client.call({"cmd": "schedule"}).get("restart")
    if plan is None:
        note("The running W4VE is older than this and has no schedule: `w4ve run --take-over` to update it.")
        return 0
    if plan.get("times") != ["%02d:%02d" % t for t in times]:
        reload_guardian(server, client, quiet=True)
        plan = client.call({"cmd": "schedule"}).get("restart") or plan
    if plan.get("next"):
        say(f"Next: {time.strftime('%a %d %b %H:%M', time.localtime(plan['next']))}")
    if plan.get("last"):
        say(f"Last: {time.strftime('%a %d %b %H:%M', time.localtime(plan['last']))}, {plan.get('last_result')}")
    return 0


def cmd_stop(args, index):
    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    client = rt.Client(server.root)
    if getattr(args, 'guardian', False):
        # What Ctrl-C does to `w4ve run`, for a guardian with no terminal.
        if not client.connected():
            say("no guardian running here")
            return 0
        client.call({"cmd": "shutdown"}, timeout=30)
        progress = Progress('Saving and stopping everything', 1, 1)
        deadline = time.monotonic() + args.grace + 60
        while client.connected() and time.monotonic() < deadline:
            progress.update(detail='')
            time.sleep(.5)
        progress.finish()
        if client.connected():
            problem(f"the guardian is still up after {args.grace + 60} s")
            return 1
        say(f"{Out.sym('ok')} Server and guardian stopped")
        # Turned off on purpose: no arrow and no "Run it now?" to undo it.
        say(Out.dim('  `w4ve run` starts everything again.'))
        Output().then(None)
        return 0
    if client.connected():
        reply = client.call({"cmd": "stop", "process": args.process,
                             "grace": args.grace}, timeout=args.grace + 60)
        if not reply.get("ok"):
            problem(reply.get("error") or reply.get("message"))
            return 1
        say(f"{Out.sym('ok')} {reply['message']}")
        return 0

    # No guardian, but there may well be a server: it survives us on purpose.
    offline = client.offline_status() or {"processes": []}
    running = [p for p in offline["processes"]
               if p["name"] == args.process and not p["stale"]]
    if not running:
        say("nothing running here")
        return 0
    pid = running[0]["pid"]
    if not args.force:
        problem(f"no guardian, but {args.process} is alive (pid {pid})")
        note("start the guardian with `w4ve run` and stop it from there, "
             "or use --force to signal it directly")
        return 1
    note(f"no guardian: signalling {args.process} (pid {pid}) directly")
    os.kill(pid, signal.SIGTERM)
    say(f"{Out.sym('ok')} sent SIGTERM to {pid}")
    return 0


def cmd_console(args, index):
    """Watch the console and type into it, without owning the process."""
    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    client = rt.Client(server.root)
    if not client.connected():
        problem("no guardian here, so there is no console to attach to")
        note("`w4ve logs` reads what was already written")
        return 1

    def typing():
        for line in sys.stdin:
            reply = client.call({"cmd": "send", "process": args.process,
                                 "text": line})
            # ⚠️ The answer is NOT printed here. A plugin's reply reaches this
            # terminal twice: once in `lines`, and once through the console
            # stream this command is already attached to. Printing both is how
            # `!!help` came out with every line of it duplicated, the two
            # copies interleaved so the title landed in the middle.
            # `w4ve plugins reload <id>` is the other caller, and that one is
            # not attached to anything, so it still prints `lines` itself.
            if not reply.get("ok"):
                problem(reply.get("message") or reply.get("error"))

    threading.Thread(target=typing, daemon=True).start()
    say(Out.dim("attached, Ctrl-C detaches (the server keeps running)"))
    try:
        client.tail(lambda name, line: say(line if name == "server"
                                           else f"[{name}] {line}"))
    except KeyboardInterrupt:
        say("\ndetached")
    return 0


def cmd_logs(args, index):
    rt = need_runtime()
    if rt is None:
        return 2
    server = need_server(args)
    run_dir = server.root / "w4ve" / "run"
    path = (run_dir / "journal.log" if args.journal
            else run_dir / f"{args.process}.console.log")
    if not path.exists():
        problem(f"{path} does not exist yet")
        return 1
    with open(path) as fh:
        if not args.follow:
            lines = fh.readlines()
            for line in lines[-args.lines:]:
                say(line.rstrip("\n"))
            return 0
        fh.seek(0, 2)
        try:
            while True:
                line = fh.readline()
                if line:
                    say(line.rstrip("\n"))
                else:
                    time.sleep(0.2)
        except KeyboardInterrupt:
            return 0


def report_runtime(server, rt):
    """The runtime half of `w4ve status`, which is what people ask first."""
    client = rt.Client(server.root)
    live = client.call({"cmd": "status"}) if client.connected() else None
    if live and live.get("ok"):
        state = live
        guardian = True
    else:
        state = client.offline_status()
        guardian = False
    if not state or not state["processes"]:
        return
    width = max(len(entry["name"]) for entry in state["processes"])
    for entry in state["processes"]:
        colour = {"running": Out.ok, "starting": Out.warn, "stopping": Out.warn,
                  "crashed": Out.bad, "killed": Out.bad}.get(entry["state"], Out.dim)
        bits = [colour(entry["state"])]
        if entry.get("ready") is True:
            bits.append("ready")
        elif entry["state"] == "starting":
            bits.append(Out.dim("not ready yet"))
        elif entry.get("ready") is None and entry["state"] == "running":
            bits.append(Out.dim("readiness unknown"))
        if entry.get("pid"):
            bits.append(Out.dim(f"pid {entry['pid']}"))
        if entry.get("uptime"):
            bits.append(Out.dim(f"up {entry['uptime'] // 60}m"))
        if entry.get("pid") and not entry.get("owned"):
            bits.append(Out.warn("adopted, over RCON" if entry.get("rcon")
                                 else "adopted, no console"))
        if entry.get("give_up"):
            bits.append(Out.bad("gave up restarting it"))
        say(f"  {entry['name'].ljust(width)} {'  '.join(bits)}")
        caps = entry.get("capabilities")
        if caps and caps.get("note"):
            say(Out.dim(f"    {caps['flavor']}: {caps['note']}"))
    if not guardian:
        say(Out.dim("  no guardian running, so this is what the last one left "
                    "written down, checked against /proc"))
    say()


# ----------------------------------------------------------------------- main

# The commands somebody needs on a normal day. `w4ve --help` shows these and
# nothing else; the other twenty are one `w4ve help` away. A first screen with
# thirty commands on it does not say "this is easy", it says "read the manual".
EVERYDAY = ("init", "run", "status", "doctor", "backup", "install", "update",
            "remove", "search", "self-update", "help")
COMMAND_HELP = {}

GETTING_STARTED = """\
getting started:
  w4ve init      look at this folder and set it up: adopts the server that is
                 here, or makes a new Fabric one
  w4ve run       start the server and look after it

`w4ve help` lists every command, `w4ve <command> --help` explains one.
Docs: https://docs.w4ve.xyz"""


def cmd_help(args, index):
    """Every command, the everyday ones first."""
    if args.names:
        for name in COMMAND_HELP:
            say(name)
        return 0
    width = max(len(name) for name in COMMAND_HELP) + 2
    say(Out.bold("Everyday"))
    for name in EVERYDAY:
        say(f"  {name.ljust(width)}{COMMAND_HELP[name]}")
    say()
    say(Out.bold("Everything else"))
    for name, text in COMMAND_HELP.items():
        if name not in EVERYDAY:
            say(f"  {name.ljust(width)}{text}")
    say()
    say(Out.dim("`w4ve <command> --help` explains one"))
    return 0


RELEASES_API = "https://api.github.com/repos/CodeW4VE/w4ve/releases/latest"


def installed_layout():
    """(prefix, bin_dir) when this w4ve was installed by install.py, else None.

    install.py keeps every version in <prefix>/releases/<version>/ and points
    a launcher in <bin_dir> at one of them. A w4ve running from a checkout is
    somebody's working copy, and replacing it from under them is not ours to do.
    """
    here = Path(__file__).resolve()
    if here.parent.parent.name != "releases":
        return None
    launcher = Path(sys.argv[0])
    bin_dir = (launcher.parent if launcher.name == "w4ve"
               else Path.home() / ".local" / "bin")
    return here.parents[2], bin_dir


def cmd_self_update(args, index):
    """Install the newest w4ve release next to this one, and switch to it."""
    try:
        release = json.loads(fetch(RELEASES_API, timeout=30))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
        problem(f"cannot ask GitHub for the newest release: {err}")
        return 1
    newest = str(release.get("tag_name", "")).lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", newest):
        problem(f"the newest release has a tag w4ve does not understand: {newest!r}")
        return 1
    if vtuple(newest) <= vtuple(VERSION):
        say(f"{Out.sym('ok')} w4ve {VERSION} is the newest")
        return 0
    say(f"w4ve {newest} is out, this is {VERSION}")
    say(Out.dim(f"    {release.get('html_url', '')}"))
    if args.check:
        return 0
    layout = installed_layout()
    if layout is None:
        problem("this w4ve runs from a checkout, not from an install: "
                "update it with git, or install the release (see the README)")
        return 2
    prefix, bin_dir = layout
    assets = {a.get("name"): a.get("browser_download_url")
              for a in release.get("assets") or []}
    archive = f"w4ve-{newest}.tar.gz"
    wanted = (archive, archive + ".sha256", "install.py")
    missing = [name for name in wanted if not assets.get(name)]
    if missing:
        problem(f"the {newest} release is missing {', '.join(missing)}")
        return 1
    say(f"  install it into {prefix}/releases/{newest}/ and point {bin_dir}/w4ve at it")
    say(Out.dim(f"  {VERSION} stays installed, so going back is one command"))
    if args.dry_run:
        say(Out.dim("dry run, nothing was downloaded"))
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            problem("not updating without -y when nobody can be asked")
            return 2
        if not ask("Update now?", default=True):
            return 0
    with tempfile.TemporaryDirectory(prefix="w4ve-update-") as work:
        work = Path(work)
        for name in wanted:
            _, error = download(assets[name], work / name, quiet=True)
            if error:
                problem(f"downloading {name} failed: {error}")
                return 1
        expected = (work / (archive + ".sha256")).read_text().split()[0]
        if sha256_of(work / archive) != expected:
            problem(f"{archive} does not match its SHA256, not installing it")
            return 1
        result = subprocess.run([sys.executable, str(work / "install.py"),
                                 "--archive", str(work / archive),
                                 "--prefix", str(prefix), "--bin-dir", str(bin_dir),
                                 "--setup", "none", "--no-path"])
        if result.returncode != 0:
            problem("the installer refused it; nothing was switched")
            return 1
        # Kept beside the releases so going back does not need the internet.
        shutil.copyfile(work / "install.py", prefix / "install.py")
    say(f"{Out.sym('ok')} w4ve {newest}")
    where = "" if prefix == Path.home() / ".local/share/w4ve" else f" --prefix {prefix}"
    if bin_dir != Path.home() / ".local/bin":
        where += f" --bin-dir {bin_dir}"
    say(Out.dim(f"    back to {VERSION}: python3 {prefix}/install.py --rollback {VERSION}{where}"))
    say(Out.dim("    a running server keeps the old version until `w4ve run --take-over` in its folder"))
    return 0


class TerminalParser(argparse.ArgumentParser):
    def _print_message(self, message, file=None):
        if message:
            Output(file or sys.stdout).write(message.rstrip('\n'))

    def error(self, message):
        self.print_usage(sys.stderr)
        problem(message)
        Output(sys.stderr).next(self.prog + ' --help')
        self.exit(2)


def build_parser():
    parser = TerminalParser(
        prog="w4ve",
        description="W4VE runs your Minecraft server and keeps it healthy.",
        epilog=GETTING_STARTED,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--index", help="catalog path or URL")
    parser.add_argument("--refresh", action="store_true",
                        help="ignore the cached catalog")
    parser.add_argument("--dir", help="server folder (default: look upwards)")
    parser.add_argument("--version", action="version", version=f"w4ve {VERSION}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>",
                                       title="everyday commands")

    def add(name, function, help_text):
        COMMAND_HELP[name] = help_text
        # Without help= argparse leaves a command out of the list in --help,
        # and it still works exactly the same.
        sub = subparsers.add_parser(
            name, description=help_text,
            **({"help": help_text} if name in EVERYDAY else {}))
        sub.set_defaults(run=function, cli_command=name)
        return sub

    init = add("init", cmd_init,
               "set this folder up: adopt the server here, or make a new one")
    init.add_argument("--name", help="what to call this server (default: the folder)")
    init.add_argument("--mc", help="Minecraft version, if it cannot be worked out")
    init.add_argument("--client", action="store_true",
                      help="this folder is a game instance, not a server")
    init.add_argument("--create", action="store_true",
                      help="make a new Fabric server here if there is none")
    init.add_argument("--accept-eula", action="store_true",
                      help=f"you accept the Minecraft EULA ({EULA_URL})")
    init.add_argument("--memory", type=float, metavar="GiB",
                      help="heap for a new server, e.g. 1.5 (default: 60%% of physical/cgroup memory, up to 8 GiB)")
    init.add_argument("--force", action="store_true",
                      help="overwrite an existing w4ve.toml")

    add("adopt", cmd_adopt, "write down what is already installed here")

    listing = add("list", cmd_list, "what the catalog has")
    listing.add_argument("--type", help="only this kind (fabric-mod, mcdr-plugin...)")
    listing.add_argument("--side", choices=["server", "client"],
                         help="only what goes on that side")
    listing.add_argument("--profile", help="only what this profile contains")
    listing.add_argument("--installed", action="store_true",
                         help="only what is installed here")

    search = add("search", cmd_search, "find a piece")
    search.add_argument("text", nargs="?", default="",
                        help="words to look for in names, summaries and tags (nothing: every piece)")

    info = add("info", cmd_info, "everything known about one piece")
    info.add_argument("id", help="the piece to explain")

    add("profiles", cmd_profiles, "curated sets of pieces")

    install = add("install", cmd_install, "download and place a piece")
    install.add_argument("ids", nargs="*", metavar="id[@version]",
                         help="pieces to install; @version pins one; "
                              "or the path of a .w4ve package")
    install.add_argument("--profile", help="install a whole profile at once")
    install.add_argument("--file", help="pick a specific asset by name")
    install.add_argument("--force", action="store_true",
                         help="install over a known conflict or an unsupported version")

    update = add("update", cmd_update, "move to the newest version")
    update.add_argument("ids", nargs="*", help="pieces to update (default: all of them)")
    update.add_argument("-v", "--verbose", action="store_true",
                        help="also say what is already up to date")
    update.add_argument("--force", action="store_true",
                        help="update even into a known conflict")

    remove = add("remove", cmd_remove, "take a piece out")
    remove.add_argument("ids", nargs="+", help="pieces to take out")

    add("repair", cmd_repair, "undo an install that was killed halfway")

    listing_plugins = add("plugins", cmd_plugins,
                          "what MCDR plugins this server has")
    listing_plugins.add_argument("--folder",
                                 help="where they live (default: plugins)")
    listing_plugins.add_argument("--python",
                                 help="the interpreter the plugins will run "
                                      "under (default: a venv in the server "
                                      "folder, or this one)")
    listing_plugins.add_argument("--load", action="store_true",
                                 help="actually load them, to see which ones run")
    listing_plugins.add_argument("action", nargs="?",
                                 help="reload, unload, load, enable, disable, "
                                      "refresh, list, status (on the running "
                                      "server)")
    listing_plugins.add_argument("target", nargs="?",
                                 help="which plugin the action is about")

    configure = add("configure", cmd_configure,
                    "answer what a piece needs told to it")
    configure.add_argument("id", help="the piece to configure")
    configure.add_argument("--all", action="store_true",
                           help="go through every setting, not only the missing ones")
    configure.add_argument("--show", action="store_true",
                           help="what is set and what is not (never prints secrets)")
    configure.add_argument("--set", action="append", metavar="name=value",
                           help="set one without prompting (repeatable)")

    http_cmd = add("http", cmd_http, "the web server config this server needs")
    http_cmd.add_argument("flavour", nargs="?", default="nginx",
                          choices=["nginx", "caddy", "check"],
                          help="which web server to write it for (default: nginx)")
    http_cmd.add_argument("--out", help="write it to a file instead of printing")
    http_cmd.add_argument('--url', help='explicit HTTPS JSON endpoint to check, without credentials/query/fragment')
    http_cmd.add_argument('--expect-software', help='required JSON software identifier')
    http_cmd.add_argument('--capability', action='append', help='require one enabled JSON capability; repeatable')
    http_cmd.add_argument('--expected-status', type=int, default=200, help='expected HTTP response status')
    http_cmd.add_argument('--ca-file', help='explicit CA bundle for a private deployment; hostname verification stays enabled')
    http_cmd.add_argument('--timeout', type=float, default=5, help='timeout in seconds, at most 10')
    http_cmd.add_argument('--json', action='store_true', help='check --url: the raw JSON result, for scripts')

    storage = add("storage", cmd_storage, "what pieces are storing, and its ceiling")
    storage.add_argument("--purge", action="store_true",
                         help="make room now, following what each piece declared")

    api_cmd = add("api", cmd_api, "the local API: tokens, and asking it things")
    api_cmd.add_argument("action", choices=["token", "tokens", "revoke", "get"],
                         help="token: issue one. tokens: list them. "
                              "revoke: take one away. get: ask a route")
    api_cmd.add_argument("name", nargs="?",
                         help="the token's name, or the route for `get`")
    api_cmd.add_argument("--scope", default="read", choices=["read", "write", "admin", "identity"],
                         help="what the token may do (default: read)")
    permissions = add('permissions', cmd_permissions, 'preview or explicitly change paired member permissions')
    permissions.add_argument('piece', help='already paired piece owner')
    permissions.add_argument('--resource', required=True, help='exact resource, for example profile:self')
    permissions.add_argument('--subject', required=True, help='canonical player subject, or * for every admitted player')
    permissions.add_argument('--grant', action='append', help='add one operation; may be repeated')
    permissions.add_argument('--revoke', action='append', help='remove one direct operation; wildcard grants still apply')
    permissions.add_argument('--clear', action='store_true', help='remove all direct grants for this resource/subject only')
    permissions.add_argument('--apply', action='store_true', help='apply after the printed preview; otherwise read only')

    dev = add("dev", cmd_dev, "write a plugin: scaffold it, check it, try it")
    dev.add_argument("action",
                     choices=["new", "check", "run", "env", "lock"],
                     help="new: scaffold one. check: conformance. run: try it. "
                          "env: build its own virtualenv. lock: freeze that "
                          "environment into a requirements.txt")
    dev.add_argument("--force", action="store_true",
                     help="for `env`, build it again over the existing one")
    dev.add_argument("name", nargs="?",
                     help="for `new`, what to call it; for the rest, the folder")
    dev.add_argument("--verbose", action="store_true",
                     help="for `check`, print every line of the conversation")

    packing = add("pack", cmd_pack, "build a .w4ve out of a folder")
    packing.add_argument("folder", help="folder with a w4ve.json in it")
    packing.add_argument("--out", help="where to leave the package")

    add("sync", cmd_sync, "leave the server as w4ve.toml says")
    status = add("status", cmd_status, "versions, pending restarts and what is running")
    status.add_argument("--json", action="store_true",
                        help="one JSON document (schema w4ve.status/1), for scripts")
    btw = add("btw", cmd_btw, "write a dated note in this server's logbook (status shows the latest)")
    btw.add_argument("text", nargs="+", help="the note")
    status.add_argument("--wait", action="store_true",
                        help="first wait until nothing is starting any more")
    doctor = add("doctor", cmd_doctor, "find what is wrong")
    doctor.add_argument("--json", action="store_true",
                        help="one JSON document (schema w4ve.doctor/1), for scripts")
    doctor.add_argument("--fix", action="store_true",
                        help="apply the fixes that are safe to apply, after asking")
    doctor.add_argument("--offline", action="store_true",
                        help="do not ask the public address anything")
    doctor.add_argument("--report", nargs="?", const="", metavar="FILE",
                        help="write one file to hand over when asking for help: doctor, status, config "
                             "and recent logs, with secrets, players' IPs and chat hidden ('-' prints it)")

    # The runtime half. None of it needs the catalog, and that matters: a
    # server has to be startable when GitHub is down.
    run = add("run", cmd_run, "start the server and look after it, in the foreground")
    run.add_argument("--no-start", action="store_true",
                     help="hold the server: start the guardian only")
    run.add_argument("--quiet", action="store_true",
                     help="do not echo the server console here")
    run.add_argument("--background", "-b", action="store_true",
                     help="start the guardian on its own and give the terminal back "
                          "once Minecraft is up; the default at a terminal (Linux and macOS)")
    run.add_argument("--here", action="store_true",
                     help="stay in this terminal with the live console; Ctrl-C stops everything")
    run.add_argument("--take-over", action="store_true",
                     help="take the running server, console and all, from the "
                          "guardian that has it, without restarting it")
    run.add_argument("--exit-with-server", action="store_true",
                     help="when Minecraft stops, stop the guardian too, like MCDR does; "
                          "what a panel (wings) expects from the container's main process")

    maintenance = add('exec-service', cmd_exec_service, 'run one maintenance command with an installed service environment')
    maintenance.add_argument('--python-module', help='use this module with the configured Python service interpreter')
    maintenance.add_argument('service', help='existing service name')
    maintenance.add_argument('command', nargs=argparse.REMAINDER, help='command and arguments after --')

    preparation = add('prepare', cmd_prepare, 'explicitly prepare an installed Python service in its own environment')
    preparation.add_argument('service', help='existing service name')
    preparation.add_argument('--python', help='Python executable used to build the environment')
    preparation.add_argument('--include', action='append', default=[], help='additional declared extra to prepare')
    preparation.add_argument('--wheelhouse', help='local directory of wheels')
    preparation.add_argument('--no-index', action='store_true', help='do not contact package indexes')
    source = add('source', cmd_source, 'prepare or inspect the local Fabric game source')
    source.add_argument('action', choices=['status', 'prepare'])
    source.add_argument('--bridge-file', help='reviewed W4VE bridge jar (default: bundled artifact)')
    source.add_argument('--fabric-api', help='reviewed Fabric API jar (default: bundled artifact)')
    source.add_argument('--java', help='Java executable to check (default: configured game executable or PATH)')
    source.add_argument('--retention', type=int, help='source event retention, 5 to 3600 seconds')
    source_policy = source.add_mutually_exclusive_group()
    source_policy.add_argument('--chat', dest='chat', action='store_const', const=True, default=None, help='explicitly capture public chat')
    source_policy.add_argument('--no-chat', dest='chat', action='store_const', const=False, help='capture presence only')

    start = add("start", cmd_start, "start the server with the guardian already up")
    start.add_argument("process", nargs="?", default="server",
                       help="which process (default: the server)")

    restart = add("restart", cmd_restart, "stop and start Minecraft, saving first; loads what waits for a restart")
    restart.add_argument("--grace", type=int, default=90,
                         help="seconds to wait before escalating (default: 90)")

    add("schedule", cmd_schedule, "when Minecraft restarts on its own ([schedule] in w4ve.toml)")

    stop = add("stop", cmd_stop, "stop the server, saving first")
    stop.add_argument("process", nargs="?", default="server",
                      help="which process (default: the server)")
    stop.add_argument("--grace", type=int, default=90,
                      help="seconds to wait before escalating (default: 90)")
    stop.add_argument("--force", action="store_true",
                      help="signal the process directly when no guardian is up")
    stop.add_argument("--guardian", action="store_true",
                      help="stop everything, the guardian too (what Ctrl-C does to `w4ve run`)")

    console = add("console", cmd_console, "attach to the live console")
    console.add_argument("process", nargs="?", default="server",
                         help="which process (default: the server)")

    logs = add("logs", cmd_logs, "read the console or the journal")
    logs.add_argument("process", nargs="?", default="server",
                      help="whose console (default: the server)")
    logs.add_argument("-f", "--follow", action="store_true",
                      help="keep printing new lines")
    logs.add_argument("-n", "--lines", type=int, default=40,
                      help="how many lines to show (default: 40)")
    logs.add_argument("--journal", action="store_true",
                      help="the guardian journal instead of the console")

    backup = add("backup", cmd_backup,
                 "snapshots of the config, and the world through its own engine")
    backup.add_argument("action", nargs="?",
                        choices=["status", "now", "list", "verify", "restore"],
                        help="status (default): what is covered. now: take one. "
                             "list. verify [id]: check every hash. restore <id>")
    backup.add_argument("id", nargs="?", help="which snapshot, for verify and restore")
    backup.add_argument("--world", action="store_true",
                        help="now: also ask the world backup engine (PrimeBackup)")
    backup.add_argument("--note", help="now: a few words to remember it by")
    backup.add_argument("--json", action="store_true",
                        help="status: one JSON document (schema w4ve.backup/1)")

    migrate = add("migrate", cmd_migrate,
                  "move a server from MCDReforged to W4VE, and back")
    migrate.add_argument("source", choices=["mcdr"], help="where the server comes from")
    migrate.add_argument("step", choices=["inspect", "plan", "cutover", "verify",
                                          "rollback", "status"],
                         help="inspect: can it move today. plan: every step and the "
                              "way back. cutover: with MCDR stopped, hand it to W4VE. "
                              "verify: is it all there. rollback: back to MCDR. "
                              "status: where the move is")
    migrate.add_argument("--load", action="store_true",
                         help="inspect: load the plugins for real, against nothing")

    community = add("community", cmd_community,
                    "the servers around this hub, and inviting one more")
    community.add_argument("action", nargs="?", choices=["list", "invite", "color", "label"], default="list",
                           help="list (default): who is in it. invite <name>: a one-time code "
                                "for another server. color|label <server> <value>: how its lines look")
    community.add_argument("name", nargs="?", help="invite: what players will call the new server; "
                                                   "color/label: which server")
    community.add_argument("value", nargs="?", help="color/label: the new colour or [label]")
    community.add_argument("--piece", help="which piece runs the community, when more than one could")
    community.add_argument("--json", action="store_true", help="list: one JSON document")

    join = add("join", cmd_join, "join another server's community with the code it gave you")
    join.add_argument("hub", help="the hub address the code came with")
    join.add_argument("code", help="the W4-XXXX-XXXX code")

    self_update = add("self-update", cmd_self_update,
                      "update w4ve itself to the newest release")
    self_update.add_argument("--check", action="store_true",
                             help="only say whether there is a newer one")
    helping = add("help", cmd_help, "every command, the everyday ones first")
    helping.add_argument("--names", action="store_true",
                         help="only the names, one per line (for scripts)")

    for name in ("run", "start", "stop", "console", "logs", "pack", "repair",
                 "plugins", "configure", "http", "storage", "dev", "api", "exec-service",
                 "prepare", "source", "permissions", "self-update", "help", "migrate",
                 "backup", "community", "join", "btw", "restart"):
        subparsers.choices[name].set_defaults(needs_index=False)

    # --help lists them in the order somebody meets them, not the order the
    # code happens to create them in.
    subparsers._choices_actions.sort(key=lambda action: EVERYDAY.index(action.dest))

    for name, sub in subparsers.choices.items():
        # `logs -n` is a line count, so it does not get the global short flag.
        if name != "logs":
            sub.add_argument("-n", "--dry-run", action="store_true",
                             help="say what would happen, change nothing")
        else:
            sub.set_defaults(dry_run=False)
        sub.add_argument("-y", "--yes", action="store_true",
                         help="answer yes to every question")
    return parser


def main(argv=None):
    previous = Out.machine
    Out.machine = '--json' in (sys.argv[1:] if argv is None else argv)
    try:
        return _main(argv)
    finally:
        Out.machine = previous


def _main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "run", None):
        # Plain `w4ve` is somebody asking where to start, not a mistake:
        # inside a server that is its status board, anywhere else the way in.
        found = Server.find(args.dir)
        if found and sys.stdin.isatty() and sys.stdout.isatty() and os.name == 'posix' \
                and not os.environ.get('W4VE_NO_CONSOLE'):
            return console(found)
        if found:
            return main(([f'--dir={args.dir}'] if args.dir else []) + ['status'])
        banner()
        say('No server here yet.')
        say(f"  {Out.paint('w4ve init --create', Palette.title)}  {Out.dim('a new Fabric server, step by step')}")
        say(f"  {Out.paint('w4ve init', Palette.title)}           {Out.dim('use a server you already have; shows the plan first')}")
        say(f"  {Out.paint('w4ve help', Palette.title)}           {Out.dim('every command')}")
        say(Out.dim('Once it exists, `w4ve run` starts it and `w4ve` shows how it is doing.'))
        Output().then('w4ve init --create')
        return 0
    previous_machine = Out.machine
    Out.machine = machine_output(args)
    cards, nexts = Output.cards, Output.nexts
    previous_runnable = Output.runnable
    # Every arrow printed from here on is pasteable where the person stands.
    with contextlib.suppress(Exception):
        found = Server.find(getattr(args, 'dir', None))
        root = Path(found.root) if found else (Path(args.dir).expanduser().resolve()
                                               if getattr(args, 'dir', None) else None)
        Output.runnable = staticmethod(
            (lambda command: runnable_here(root, command)) if root else
            (lambda command: runnable_here(Path.cwd().resolve(), command)))
    try:
        try:
            empty = {"schema": 1, "pieces": {}, "profiles": {}}
            if not getattr(args, "needs_index", True):
                index = empty
            elif args.cli_command in ("init", "status", "doctor"):
                # These work without the catalog; it only adds names and
                # updates. A new server on a machine without internet yet
                # used to stop here with a network traceback.
                index = load_index(args.index, args.refresh, optional=True)
                if index is None:
                    note("the catalog is unreachable right now; carrying on without it")
                    index = empty
            else:
                index = load_index(args.index, args.refresh)
            if index.get("schema", 1) > 1:
                problem(f"this catalog is schema {index['schema']}, "
                        f"this w4ve only understands 1. Update it.")
                return 2
            result = args.run(args, index)
        except SetupFailure as exc:
            problem(str(exc))
            result = 1
        except KeyboardInterrupt:
            # Ctrl+C at a question or while working: out, cleanly, no traceback.
            say(Out.dim("Stopped. Nothing else was changed."))
            result = 130
        except GoBack:
            # Esc at the first question: there is nothing before it, so out.
            say(Out.dim("Stopped. Nothing else was changed."))
            result = 3
        except BrokenPipeError:
            # `w4ve list | head`: whoever was reading left early. Nothing went
            # wrong here, and it used to end in a traceback and an error log
            # (seen in the banco's logs, 21-dic). Point stdout at nothing so the
            # flush on the way out does not raise again.
            try:
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            except (OSError, ValueError, AttributeError):
                pass
            return 0
        except Exception as exc:
            if os.environ.get('W4VE_DEBUG'):
                raise
            # A traceback on screen is noise to an admin and the only clue for
            # whoever fixes it: the clue goes to a file, the screen gets one line.
            saved = save_error_log(args, exc)
            problem(f"w4ve hit an unexpected error: {type(exc).__name__}: {exc}")
            say(Out.dim(f"  Full detail: {saved}" if saved else "  Run it again with W4VE_DEBUG=1 to see the detail."))
            Output(sys.stderr).then('w4ve doctor')
            result = 1
        except SystemExit as exc:
            # An error that already said its fix ("-> w4ve init") is complete.
            if exc.code and not Out.machine and Output.cards == cards and Output.nexts == nexts:
                Output(sys.stderr).card(None, journey_after_error(args), kind='bad')
            raise
        if result in (3, 130):
            # Ctrl+C, Ctrl+D or Esc at the first question: the person chose to
            # leave. No next step, no "Run it now?" (4-nov, found by the keys test).
            return result
        if not Out.machine and Output.cards == cards:
            if result:
                if Output.nexts == nexts:
                    # The error above said what went wrong; `<command> --help`
                    # never fixed one (4-nov). The way forward from here, if any.
                    Output(sys.stderr).card(None, journey_after_error(args), kind='bad')
            else:
                command_card(args)
        offer_next_step(args, nexts)
        return result
    finally:
        Out.machine = previous_machine
        Output.runnable = previous_runnable


def save_error_log(args, exc):
    """Write what went wrong to w4ve/logs in the server (or the user cache)."""
    import traceback
    server = None
    with contextlib.suppress(Exception):
        server = Server.find(getattr(args, 'dir', None))
    folder = (Path(server.root) / "w4ve" / "logs" if server
              else Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "w4ve" / "logs")
    path = folder / time.strftime("error-%Y%m%d-%H%M%S.log")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(f"w4ve {VERSION}  {' '.join(sys.argv[1:])}\n\n"
                        + ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
                        encoding='utf-8')
    except OSError:
        return None
    home = str(Path.home())
    return '~' + str(path)[len(home):] if str(path).startswith(home + os.sep) else str(path)


def machine_output(args):
    """Artifacts and child-process streams keep their exact public format."""
    command = args.cli_command
    return (bool(getattr(args, 'json', False))
            or command == 'exec-service'
            or (command == 'help' and getattr(args, 'names', False))
            or (command == 'api' and args.action == 'get')
            or (command == 'source' and args.action == 'status')
            or (command == 'http' and (not args.out or args.flavour == 'check' or args.dry_run)))


# `run`: after the guardian stops there is nothing to offer. In a container the
# guardian is PID 1 and wings gives it a TTY, so "Run it now?" waited forever
# for an answer and the container never exited (found under wings, 7-dic).
NOT_OFFERED = ('console', 'logs', 'help', 'run')


def offer_next_step(args, nexts):
    """"Run it now?" under the arrow, so the way forward is Enter, not copy and paste.

    Asked on 4-nov ("next step with Tab"): a program cannot type into the
    shell's prompt, but it can offer to run the step itself. Only at a real
    terminal, never for scripts, JSON, Docker or a step with <placeholders>.
    """
    command = Output.last_next
    if (Out.machine or Output.nexts == nexts or not command or '<' in command
            or os.name != 'posix' or args.cli_command in NOT_OFFERED
            or os.environ.get('W4VE_NO_OFFER') or getattr(args, 'yes', False)
            or not (sys.stdin.isatty() and sys.stdout.isatty())):
        return
    try:
        if not ask('Run it now?', default=True):
            return
    except (GoBack, KeyboardInterrupt, EOFError):
        say()  # Esc, Ctrl+C or Ctrl+D here mean "not now", never a traceback
        return
    sys.stdout.flush()
    sys.stderr.flush()
    os.environ.setdefault('W4VE_SHELL_CWD', os.getcwd())
    os.execvp('/bin/sh', ['/bin/sh', '-c', command])


CONSOLE_HINT = ("Enter runs the next step · / lists commands · Tab completes · "
                "/btw leaves a note · Esc or Ctrl+D leaves")


def add_note(root, text):
    """One dated line in this server's logbook, with who wrote it."""
    import getpass
    notes = Path(root) / 'w4ve' / 'notes.md'
    notes.parent.mkdir(parents=True, exist_ok=True)
    who = '?'
    with contextlib.suppress(Exception):
        who = getpass.getuser()
    with notes.open('a', encoding='utf-8') as stream:
        stream.write(f"- {time.strftime('%Y-%m-%d %H:%M')}  {who}: {' '.join(text.split())}\n")


def recent_notes(root, count=3):
    """The last notes of the logbook, newest first, as written."""
    with contextlib.suppress(OSError):
        lines = [l[2:].strip() for l in (Path(root) / 'w4ve' / 'notes.md').read_text(encoding='utf-8').splitlines()
                 if l.startswith('- ')]
        return list(reversed(lines[-count:]))
    return []


def show_notes(root):
    notes = recent_notes(root)
    if notes:
        say(Out.bold('Notes') + Out.dim('  (/btw in the console adds one)'))
        for line in notes:
            say(Out.dim('  ' + line))


def console(server):
    """`w4ve` alone at a terminal: the board, then a prompt (4-nov, the admin's idea).

    In the spirit of Claude Code: Enter on an empty line runs the next step
    of the way, `/` lists the commands, Tab completes them, `/btw` writes a
    note in this server's journal without leaving, and any command is typed
    without `w4ve` in front. Scripts and pipes keep the plain status board.
    """
    root = Path(server.root)
    # Inside the console Enter already runs the next step: no "Run it now?".
    os.environ['W4VE_NO_OFFER'] = '1'
    main(['--dir', str(root), 'status'])
    say()
    say(Out.dim(CONSOLE_HINT))
    names = sorted(set(COMMAND_HELP) | {'btw', 'exit'})
    env = {**os.environ, 'W4VE_NO_OFFER': '1', 'W4VE_NO_CONSOLE': '1'}
    while True:
        following = journey_next(Server(root))
        shown = following or 'nothing pending'
        try:
            line = read_line(Out.paint('w4ve', Palette.title) + Out.dim(f' ({shown}) ') + Out.paint('› ', Palette.question),
                             options=['/' + n for n in names]).strip()
        except (GoBack, KeyboardInterrupt, EOFError):
            say(Out.dim('bye'))
            return 0
        if not line:
            if not following:
                say(Out.dim('  Everything is running; nothing to do. `/` lists what you can do.'))
                continue
            line = following
        if line in ('/', '/help', 'help', '?'):
            for name in names:
                say(f"  {Out.paint('/' + name, Palette.title):<28} {Out.dim(COMMAND_HELP.get(name, ''))}")
            continue
        if line in ('/exit', '/quit', 'exit', 'quit'):
            return 0
        command = line[1:] if line.startswith('/') else line
        if command.startswith('btw'):
            note_text = command[3:].strip()
            if not note_text:
                say(Out.dim('  /btw <anything>: a note in w4ve/notes.md with the date, for you or whoever comes next'))
                continue
            add_note(root, note_text)
            say(f"{Out.sym('ok')} noted in w4ve/notes.md")
            continue
        if command.startswith('w4ve '):
            command = command[5:]
        if command.startswith(('sudo ', 'cd ')) or ' && ' in command:
            subprocess.run(['/bin/sh', '-c', command], cwd=root, env=env)
        else:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), '--dir', str(root)]
                           + shlex.split(command), cwd=root, env=env)
        say()


def journey_after_error(args):
    """Where to go after a command that failed and said why, or None."""
    with contextlib.suppress(Exception):
        server = Server.find(getattr(args, 'dir', None))
        if server:
            following = journey_next(server)
            # Never the command that just failed: that is a circle with one step.
            if following and following.split()[:2] != ['w4ve', args.cli_command]:
                return following
    return None


def command_card(args):
    # Commands that already said what happened ("✓ server started") get no
    # second line saying it again ("Start request completed", 4-nov).
    messages = {'adopt': 'Existing files recorded', 'update': 'Update checked',
                'remove': 'Removed', 'sync': 'Synchronized', 'permissions': 'Member policy saved',
                'configure': 'Settings saved', 'http': 'Web server configuration written',
                'repair': 'Recovery check done', 'pack': 'Package built',
                'preflight': 'Preflight done', 'migrate': 'Migration step done',
                'backup': 'Backup done', 'self-update': 'W4VE is up to date'}
    fixed = {'help': 'w4ve init', 'info': 'w4ve install <piece>', 'pack': 'w4ve install <file.w4ve>',
             'stop': None, 'console': None, 'logs': None, 'search': None, 'list': None}
    if args.cli_command in fixed:
        command = fixed[args.cli_command]
    else:
        command = None
        with contextlib.suppress(Exception):
            server = Server.find(getattr(args, 'dir', None))
            command = journey_next(server) if server else 'w4ve init'
    done = ('Plan reviewed; no changes applied' if getattr(args, 'dry_run', False)
            else None if getattr(args, 'nothing_written', False)
            else messages.get(args.cli_command))
    Output().card(done, command)

if __name__ == "__main__":
    sys.exit(main())
