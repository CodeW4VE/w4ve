"""Known ways a setup breaks, each with a code, the plain cause and the fix.

Why this exists (20-dic-2026, a from-scratch install on a clean Ubuntu VPS):
every serious problem that test found was one W4VE could have named itself,
and three of them it reported as "0 problems". A person cannot debug "health
check failing"; they can run `chmod o+x /home/ana`. So a check that finds a
known condition does not return a sentence, it returns a Finding: a short
code, what is wrong *here* (with this machine's paths and names), the exact
command that fixes it, and a page that explains the why.

The codes are stable. They are what a person pastes in a Discord channel, and
what the docs page `fixes.md` has an anchor for (a test keeps the two in step).
"""
import ipaddress
import json
import os
import secrets
import socket
import ssl
import stat
import http.client
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

DOCS = "https://docs.w4ve.xyz/guide/w4ve/fixes.html"

# code -> (title, why it happens). The title is what the docs page uses as its
# heading; the why is one or two sentences, said once, there.
CATALOG = {
    "HTTP-PERM": (
        "The web server cannot read the folders W4VE gives it",
        "Caddy and nginx run as their own user (caddy, www-data). Most Linux "
        "systems make each home folder private, so that user cannot walk into "
        "it and every picture, song and emote answers 403."),
    "HTTP-ROUTE": (
        "A public address does not reach what it should",
        "The web server configuration is missing a route, is older than the "
        "pieces installed, or was not reloaded after it changed."),
    "HTTP-UNREACHABLE": (
        "The public address does not answer at all",
        "The name does not point at this machine yet, ports 80/443 are closed "
        "in a firewall, or the web server is not running."),
    "HTTP-CERT": (
        "The public address has no valid certificate",
        "Games refuse a hub whose certificate they cannot check. Caddy gets one "
        "by itself once the name points at this machine and port 80 is open."),
    "HTTPS-NEEDED": (
        "This needs an https:// address",
        "Community chat and server pairing only talk to a hub over HTTPS, so a "
        "player's session never crosses the internet in the clear. No domain? "
        "A free name like 1-2-3-4.sslip.io points at your IP and Caddy can get "
        "a certificate for it."),
    "ADDRESS-PRIVATE": (
        "The public address points at a private IP",
        "Players outside your network cannot reach 10.x, 172.16-31.x or "
        "192.168.x addresses."),
    "PAIRING-STALE": (
        "The hub and the server mod are not linked (yet)",
        "W4VE writes a pairing file for the hub and one for the server mod "
        "when the piece is configured with an https address. It is missing or "
        "was written for a different address."),
    "RESTART-NEEDED": (
        "A change waits for Minecraft to restart",
        "The server mod reads some settings only when Minecraft starts."),
}


@dataclass
class Finding:
    code: str
    detail: str                 # what is wrong here, with this machine's names
    fix: str = ""               # the command or action, said exactly
    apply: object = None        # callable doing the fix, only when it is safe
    level: str = "problem"      # problem | warning

    @property
    def title(self):
        return CATALOG[self.code][0]

    @property
    def more(self):
        return f"{DOCS}#{self.code.lower()}"

    def text(self):
        return f"[{self.code}] {self.detail}"

    def as_json(self):
        return {"code": self.code, "level": self.level, "detail": self.detail,
                "fix": self.fix, "more": self.more, "can_apply": self.apply is not None}


# ------------------------------------------------------------ public address

def public_urls(server):
    """Every public address a piece was told about, `public_url` settings first."""
    found = []
    for values in (server.config.get("settings") or {}).values():
        if isinstance(values, dict):
            url = values.get("public_url")
            if isinstance(url, str) and url.strip():
                found.append(url.strip().rstrip("/"))
    return list(dict.fromkeys(found))


def sslip_name(ip):
    """`203.0.113.7` -> `203-0-113-7.sslip.io`, a name that resolves to it.

    sslip.io answers any `a-b-c-d.sslip.io` with a.b.c.d, so a person with a
    VPS and no domain still has a name Caddy can get a certificate for.
    """
    address = ipaddress.ip_address(ip)
    if address.version == 6:
        return address.exploded.replace(":", "-") + ".sslip.io"
    return str(address).replace(".", "-") + ".sslip.io"


def local_public_ip():
    """This machine's own public IPv4, when the system already knows it.

    Asked of the kernel (which interface would reach the internet), never of a
    service on the internet: on a VPS the public IP is on the interface; at
    home or in a container it is not, and then there is nothing to suggest.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))   # TEST-NET, nothing is sent
        address = ipaddress.ip_address(probe.getsockname()[0])
    except OSError:
        return None
    finally:
        probe.close()
    if address.is_private or address.is_loopback or address.is_link_local:
        return None
    return str(address)


def suggested_address():
    ip = local_public_ip()
    return f"https://{sslip_name(ip)}" if ip else None


# ------------------------------------------------------- folders it serves

def served_folders(server, routes):
    root = Path(server.root).resolve()
    return [(route, (root / route["serve"]).resolve()) for route in routes if route.get("serve")]


def blocked_directories(folder):
    """Directories between / and `folder` that other users cannot walk through.

    Only the execute bit matters for walking; nobody needs to *list* a home
    folder to read a file deep inside it, so the fix is `o+x`, not `o+r`.
    """
    blocked = []
    path = Path(folder)
    for directory in [path, *path.parents]:
        try:
            mode = directory.stat().st_mode
        except OSError:
            continue
        if not mode & stat.S_IXOTH:
            blocked.append(directory)
    return list(reversed(blocked))


def check_permissions(server, routes):
    """HTTP-PERM: can a web server running as another user read what it serves?"""
    if os.name != "posix":
        return []
    blocked = {}
    unreadable = []
    for route, folder in served_folders(server, routes):
        if not folder.exists():
            continue
        for directory in blocked_directories(folder):
            blocked.setdefault(directory, []).append(route["path"])
        for item in list(folder.iterdir())[:20]:
            try:
                if item.is_file() and not item.stat().st_mode & stat.S_IROTH:
                    unreadable.append(item)
            except OSError:
                continue
    findings = []
    if blocked:
        dirs = list(blocked)
        mine = [d for d in dirs if _owned_by_me(d)]
        command = "chmod o+x " + " ".join(_quote(d) for d in dirs)
        if len(mine) != len(dirs):
            command = "sudo " + command
        findings.append(Finding(
            "HTTP-PERM",
            f"your web server cannot walk into {_human_list(dirs)}, so it answers 403 "
            f"for {', '.join(sorted({p for v in blocked.values() for p in v})[:4])}",
            fix=command + "   (lets others pass through, not list: your files stay private)",
            apply=(lambda dirs=dirs: [os.chmod(d, d.stat().st_mode | stat.S_IXOTH) for d in dirs])
            if len(mine) == len(dirs) else None))
    if unreadable:
        findings.append(Finding(
            "HTTP-PERM",
            f"{len(unreadable)} served file(s) are readable only by you, e.g. {unreadable[0].name}",
            fix="chmod o+r " + " ".join(_quote(p) for p in unreadable[:5]),
            apply=(lambda files=unreadable: [os.chmod(p, p.stat().st_mode | stat.S_IROTH) for p in files])))
    return findings


def _owned_by_me(path):
    try:
        return path.stat().st_uid == os.geteuid()
    except (OSError, AttributeError):
        return False


def _quote(path):
    text = str(path)
    return text if all(c.isalnum() or c in "/._-" for c in text) else "'" + text.replace("'", "'\\''") + "'"


def _human_list(items):
    items = [str(i) for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# ------------------------------------------------------------ live routes

@dataclass
class RouteResult:
    name: str
    path: str
    ok: bool
    said: str = ""
    finding: Finding = None


def _get(base, path, ca_file=None, timeout=5):
    target = urllib.parse.urlsplit(base)
    port = target.port or (443 if target.scheme == "https" else 80)
    if target.scheme == "https":
        context = ssl.create_default_context(cafile=ca_file)
        connection = http.client.HTTPSConnection(target.hostname, port, context=context, timeout=timeout)
    else:
        connection = http.client.HTTPConnection(target.hostname, port, timeout=timeout)
    try:
        connection.request("GET", path, headers={"User-Agent": "w4ve-route-check/1",
                                                 "Accept": "application/json, */*"})
        response = connection.getresponse()
        body = response.read(65536)
        return response.status, (response.getheader("Content-Type") or ""), body
    finally:
        connection.close()


def check_routes(server, routes, base=None, ca_file=None, timeout=5):
    """Ask the public address for every declared route, the way a player would.

    Static folders get a real file dropped in them and fetched back, which is
    the only honest test of a folder route (the 20-dic install answered 200 on
    every proxied route and 403 on every folder). Proxied routes count as
    reached when the answer comes from the service, which speaks JSON, rather
    than from the web server's own 404/502 page.
    """
    base = (base or (public_urls(server) or [None])[0])
    if not base:
        return None, []
    base = base.rstrip("/")
    results = []
    # One connection problem is one finding, not twelve.
    try:
        _get(base, "/", ca_file=ca_file, timeout=timeout)
    except ssl.SSLCertVerificationError as exc:
        return base, [RouteResult("*", "/", False, "certificate not valid",
                                  Finding("HTTP-CERT", f"{base} answers with a certificate that cannot be "
                                          f"checked ({getattr(exc, 'verify_message', '') or 'not trusted'})",
                                          fix="point the name at this machine, open port 80 and 443, "
                                              "and let Caddy get the certificate"))]
    except ConnectionRefusedError:
        # The name reaches a machine and nothing listens there: the usual
        # state right after installing a piece, before any web server.
        target = urllib.parse.urlsplit(base)
        return base, [RouteResult("*", "/", False, "nothing listening",
                                  Finding("HTTP-UNREACHABLE", f"nothing is listening at {target.hostname}:"
                                          f"{target.port or (443 if target.scheme == 'https' else 80)}, so "
                                          "no web server is in front of the pieces yet",
                                          fix="sudo apt install caddy, then `w4ve http caddy | sudo tee "
                                              "/etc/caddy/Caddyfile` and sudo systemctl reload caddy "
                                              "(or `w4ve http nginx` for nginx)"))]
    except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
        return base, [RouteResult("*", "/", False, "no answer",
                                  Finding("HTTP-UNREACHABLE", f"{base} does not answer ({exc.__class__.__name__}: "
                                          f"{exc})", fix="check the DNS record, the firewall (80/443) and that "
                                          "the web server is running"))]
    root = Path(server.root).resolve()
    for route in routes:
        path = route["path"]
        if route.get("serve"):
            folder = (root / route["serve"]).resolve()
            name = f"w4ve-probe-{secrets.token_hex(4)}.txt"
            marker = secrets.token_hex(8)
            probe = folder / name
            try:
                folder.mkdir(parents=True, exist_ok=True)
                probe.write_text(marker)
                os.chmod(probe, 0o644)
                status, _kind, body = _get(base, path.rstrip("/") + "/" + name, ca_file, timeout)
            except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
                status, body = None, str(exc).encode()
            finally:
                try:
                    probe.unlink()
                except OSError:
                    pass
            ok = status == 200 and body.strip() == marker.encode()
            said = "serves its files" if ok else (f"answers {status}" if status else "no answer")
            finding = None
            if not ok:
                hint = ("the web server cannot read the folder (see HTTP-PERM)" if status == 403
                        else "the route is missing from the web server" if status == 404
                        else "it answered something else")
                finding = Finding("HTTP-ROUTE", f"{path} {said}: {hint}",
                                  fix="`w4ve http caddy` (or nginx) again, put it in place and reload the web server")
            results.append(RouteResult(route["name"], path, ok, said, finding))
            continue
        ask_path = path if route.get("exact") else path.rstrip("*")
        try:
            status, kind, body = _get(base, ask_path, ca_file, timeout)
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            results.append(RouteResult(route["name"], path, False, "no answer",
                                       Finding("HTTP-ROUTE", f"{path} does not answer ({exc})",
                                               fix="check the web server is running")))
            continue
        from_service = "json" in kind.lower()
        if not from_service and body[:1] in (b"{", b"["):
            try:
                json.loads(body)
                from_service = True
            except ValueError:
                pass
        ok = status not in (502, 503, 504) and (from_service or (status < 400 and "html" not in kind.lower()))
        if ok:
            said = "reaches the service"
            finding = None
        else:
            said = f"answers {status}"
            hint = ("the service behind it is not running (`w4ve status`)" if status in (502, 503, 504)
                    else "the route is missing from the web server" if status == 404
                    else "something other than the service answered")
            finding = Finding("HTTP-ROUTE", f"{path} {said}: {hint}",
                              fix="`w4ve http caddy` (or nginx) again, put it in place and reload the web server")
        results.append(RouteResult(route["name"], path, ok, said, finding))
    return base, results


# ------------------------------------------------------------ addresses

def check_addresses(server, native_wanted):
    """HTTPS-NEEDED / ADDRESS-PRIVATE for the addresses pieces were given."""
    findings = []
    for url in public_urls(server):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" and native_wanted:
            suggestion = suggested_address()
            fix = ("w4ve configure wavechat-server --set public_url=https://" + (parts.hostname or "your.domain")
                   + " once it has a certificate")
            if suggestion:
                fix += f"; no domain? --set public_url={suggestion}"
            fix += "; or without community chat: w4ve configure wavechat-server --set native_chat=no"
            findings.append(Finding("HTTPS-NEEDED", f"the public address {url} is not https, so community "
                                    "chat and pairing stay off", fix=fix))
        host = parts.hostname or ""
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None and (literal.is_private or literal.is_loopback):
            findings.append(Finding("ADDRESS-PRIVATE", f"{url} is a private address", level="warning",
                                    fix="use this machine's public IP or a name that points at it"))
    return findings
