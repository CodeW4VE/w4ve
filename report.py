"""`w4ve doctor --report`: one file that says what is wrong, safe to hand over.

Why (20-dic-2026, prueba 2): every problem that test found took somebody
asking for the doctor output, then the logs, then the config, one at a time.
A person who needs help should be able to run one command and attach one file
to a Discord message. So this gathers what a helper asks for first, and hides
what must not leave the machine before anybody has to think about it:

- secrets: anything named token, secret, password, key or webhook; Discord
  bot tokens and webhook URLs; W4VE proofs; Bearer headers; user:pass@ in URLs.
- players: their IP addresses, and what they said in chat (a report gets
  pasted in public channels; a player's private message must not go with it).

Nothing is sent anywhere. The file is written with mode 600 and the person is
told to read it before passing it on.
"""
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

HIDDEN = "<hidden>"
LOG_LINES = {"journal": 80, "service": 80, "minecraft": 150}
MAX_BYTES = 256 * 1024

SECRET_NAME = r"(?:token|secret|password|passwd|api[_-]?key|webhook)"
_RULES = [
    # "token": "..."  /  token = "..."  /  token: ...  (JSON, TOML, YAML, env)
    (re.compile(r'(?i)("?[\w.-]*' + SECRET_NAME + r'[\w.-]*"?\s*[:=]\s*)("(?:[^"\\]|\\.)*"|\'[^\']*\'|[^\s,}]+)'),
     lambda m: m.group(1) + ('"' + HIDDEN + '"' if m.group(2)[:1] in "\"'" else HIDDEN)),
    (re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\S+"), lambda m: HIDDEN),
    (re.compile(r"\b[A-Za-z\d_-]{23,28}\.[A-Za-z\d_-]{6,7}\.[A-Za-z\d_-]{27,40}\b"), lambda m: HIDDEN),
    (re.compile(r"\bw4ve1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), lambda m: HIDDEN),
    (re.compile(r"(?i)\b(bearer\s+)\S+"), lambda m: m.group(1) + HIDDEN),
    (re.compile(r"(\w+://)[^/\s:@]+:[^/\s@]+@"), lambda m: m.group(1) + HIDDEN + "@"),
]
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
# Candidates only; ipaddress decides (a log's "12:00:01" looks like one and is not).
_IPV6 = re.compile(r"(?<![\w:.])[0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{0,4}){2,7}(?![\w:])")
# Minecraft chat as the server logs it: "<Name> text", "[Not Secure] <Name> text",
# and private messages ("Name whispers to you", "You whisper to Name").
_CHAT = re.compile(r"(\]:\s*(?:\[Not Secure\]\s*)?)(<[^>\s]{1,40}>\s).*$")
_WHISPER = re.compile(r"(\]:\s*).*\b(?:whispers to|You whisper to)\b.*$")


def redact(text):
    """Secrets out, anywhere."""
    for pattern, replace in _RULES:
        text = pattern.sub(replace, text)
    return text


def redact_log(text):
    """Secrets out, and what players are: their IPs and what they said."""
    out = []
    for line in redact(text).splitlines():
        line = _CHAT.sub(lambda m: m.group(1) + m.group(2) + "[chat hidden]", line)
        line = _WHISPER.sub(lambda m: m.group(1) + "[private message hidden]", line)
        line = _IPV4.sub(_keep_loopback, line)
        line = _IPV6.sub(_ipv6_or_not, line)
        out.append(line)
    return "\n".join(out)


def _ipv6_or_not(match):
    import ipaddress
    text = match.group(0)
    try:
        address = ipaddress.IPv6Address(text)
    except ValueError:
        return text
    return text if address.is_loopback or address.is_unspecified else "<ip>"


def _keep_loopback(match):
    # 127.0.0.1 and the 0.0.0.0 a server binds to say something and identify nobody.
    return match.group(0) if match.group(0).startswith(("127.", "0.0.0.0")) else "<ip>"


def tail(path, lines):
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - lines * 400))
            data = handle.read().decode("utf-8", "replace")
    except OSError as exc:
        return f"(could not read: {exc.__class__.__name__})"
    return "\n".join(data.splitlines()[-lines:])


def java_version(command="java"):
    try:
        done = subprocess.run([command, "-version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"(no java: {exc.__class__.__name__})"
    return (done.stderr or done.stdout).strip()


def logs(root, game_dir):
    """(title, path, how many lines) for every log a helper reads first."""
    run = Path(root) / "w4ve/run"
    found = [("W4VE guardian journal", run / "journal.log", LOG_LINES["journal"])]
    for console in sorted(run.glob("*.console.log")):
        found.append((f"service {console.name[:-len('.console.log')]}", console, LOG_LINES["service"]))
    found.append(("Minecraft (logs/latest.log)", Path(root) / game_dir / "logs/latest.log", LOG_LINES["minecraft"]))
    return found


def build(server, version, doctor, status, *, now=None):
    """The report, as text. `doctor` and `status` are the --json documents (dicts)."""
    now = now or time.time()
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now))
    parts = [
        "W4VE report",
        "Made by `w4ve doctor --report`. Secrets, players' IPs and chat are hidden.",
        "Read it before you send it: it is your server, you decide what leaves it.",
        "",
        f"made     {stamp}",
        f"w4ve     {version}",
        f"python   {platform.python_version()} ({sys.executable})",
        f"system   {platform.platform()}",
        f"server   {Path(server.root).name}  (Minecraft {server.mc or '?'}, Java {server.java or '?'})",
    ]

    parts += ["", "== doctor =="]
    parts.append(f"health: {doctor.get('health', '?')}")
    for finding in doctor.get("findings") or []:
        parts.append(f"[{finding.get('code')}] {finding.get('detail')}")
        if finding.get("fix"):
            parts.append(f"    fix: {finding['fix']}")
    coded = {f"[{f.get('code')}] {f.get('detail')}" for f in doctor.get("findings") or []}
    for kind in ("problems", "warnings"):
        for line in doctor.get(kind) or []:
            if line not in coded:
                parts.append(f"{kind[:-1]}: {line}")

    parts += ["", "== status =="]
    for process in status.get("processes") or []:
        name = process.get("name", "?")
        state = process.get("state", "?")
        ready = " ready" if process.get("ready") else ""
        parts.append(f"{name:<22} {state}{ready}")
    for piece in status.get("pieces") or []:
        extra = []
        if piece.get("pending_restart"):
            extra.append("waits for restart")
        if piece.get("update_available"):
            extra.append(f"update to {piece.get('latest')}")
        if not piece.get("configured", True):
            extra.append("settings missing")
        parts.append(f"piece {piece.get('id'):<20} {piece.get('version')}" + (f"  ({', '.join(extra)})" if extra else ""))

    parts += ["", "== w4ve.toml =="]
    try:
        parts.append(redact((Path(server.root) / "w4ve.toml").read_text(encoding="utf-8")).rstrip())
    except OSError as exc:
        parts.append(f"(could not read: {exc.__class__.__name__})")
    parts.append("(w4ve/secrets.json is never included)")

    parts += ["", "== java -version =="]
    parts.append(java_version(_java_of(server)))

    for title, path, lines in logs(server.root, server.game_dir):
        if not Path(path).exists():
            continue
        parts += ["", f"== {title}, last {lines} lines =="]
        parts.append(redact_log(tail(path, lines)))

    text = "\n".join(parts) + "\n"
    data = text.encode("utf-8")
    if len(data) > MAX_BYTES:
        text = data[:MAX_BYTES].decode("utf-8", "ignore") + "\n(cut: the report is limited to 256 KB)\n"
    return text


def _java_of(server):
    """The java the server really starts with, when `start` names one."""
    start = str((server.config.get("server") or {}).get("start") or "")
    first = start.split()[0] if start.split() else ""
    return first if first.endswith("java") else "java"


def default_path(server, now=None):
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(now or time.time()))
    return Path(server.root) / f"w4ve-report-{Path(server.root).name}-{stamp}.txt"


def write(path, text):
    path = Path(path)
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def doctor_json(text):
    """The JSON document out of what `doctor --json` printed (nothing else is on stdout)."""
    start = text.find("{")
    return json.loads(text[start:]) if start >= 0 else {}
