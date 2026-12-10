"""This server in its community: telling the hub who is on it, and asking who is on the others.

`w4ve join` leaves the identity the WaveChat companion uses in
`config/wavechat/w4ve-identity.json`: community, instance, the pairing secret
and the hub's public address. The same identity is enough for W4VE to speak
for this server, so nothing else has to be set up:

  * **telling**: the complete list of who is on this server, names and which of
    them are bots, sent to the hub on every change and on a heartbeat, so the
    hub can tell "nobody is there" from "that server went quiet";
  * **asking**: the community board, every server of the community with who is
    on each, for a plugin to show (joinboard is the first).

The list comes from the console (`mcdr.info.PlayerTracker`), not from a mod:
a server that only runs W4VE already knows who logged in, and from where.

Proofs are the same `w4ve-instance1` the companion signs (HMAC-SHA256 with the
pairing secret, two minutes long); the hub trades one for a five minute
instance session, which is kept and renewed before it runs out.
"""
import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

IDENTITY_FILE = "config/wavechat/w4ve-identity.json"
BEAT = 30.0           # resend the list this often even if nothing changed
TICK = 2.0            # how often the list is looked at for changes
BOARD_CACHE = 5.0     # a board this recent is reused instead of asked again
TIMEOUT = 10
PROOF_LIFETIME = 120


class CommunityError(Exception):
    pass


def _b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def instance_proof(secret, community, instance, now=None):
    """A one-use proof that this is `instance` of `community`, as the companion makes it."""
    now = int(time.time() if now is None else now)
    payload = {"community": community, "instance": instance, "audience": "wavechat",
               "issued": now, "expires": now + PROOF_LIFETIME, "nonce": secrets.token_hex(16)}
    body = "w4ve-instance1." + _b64(json.dumps(payload, separators=(",", ":")).encode())
    return body + "." + _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())


def read_identity(path):
    """The identity `w4ve join` wrote, or None if this server is in no community."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or data.get("schema") != 1
            or not all(isinstance(data.get(k), str) and data.get(k) for k in
                       ("community", "instance", "secret", "public_url"))
            or not data["public_url"].startswith(("https://", "http://"))):
        return None
    return data


class CommunityLink:
    """One server's link to its community's hub. Thread safe."""

    def __init__(self, identity, players, log=print, clock=time.time, opener=None):
        self.identity = identity
        self.hub = identity["public_url"].rstrip("/")
        # () -> list of {"name", "uuid", "bot"}, or None while the server is
        # not running: then nothing is sent and the hub calls it unknown.
        self.players = players
        self.log = log
        self.clock = clock
        self.opener = opener or urllib.request.urlopen
        self.lock = threading.Lock()
        self._token, self._token_until = "", 0.0
        self._sent, self._sent_at = None, 0.0
        self._board, self._board_at = None, 0.0
        self._failing = False
        self._stop = threading.Event()
        self._thread = None

    @classmethod
    def for_game_dir(cls, game_dir, players, log=print):
        identity = read_identity(Path(game_dir) / IDENTITY_FILE)
        return cls(identity, players, log) if identity else None

    @property
    def instance(self):
        return self.identity["instance"]

    # ------------------------------------------------------------------ http

    def _request(self, method, path, body=None, token=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "w4ve-community"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(self.hub + path, data=data, method=method, headers=headers)
        try:
            with self.opener(request, timeout=TIMEOUT) as response:
                return json.loads(response.read(1 << 20) or b"{}")
        except urllib.error.HTTPError as exc:
            raise CommunityError("hub said %d on %s" % (exc.code, path)) from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise CommunityError("hub unreachable: %s" % exc) from exc

    def _session(self):
        now = self.clock()
        if self._token and now < self._token_until - 30:
            return self._token
        # Wall clock, not `self.clock`: the hub checks the proof against its own.
        proof = instance_proof(self.identity["secret"], self.identity["community"],
                               self.identity["instance"])
        answer = self._request("POST", "/v2/chat/transport/session", {"proof": proof})
        token, expires = answer.get("token"), answer.get("expires")
        if not isinstance(token, str) or not isinstance(expires, int):
            raise CommunityError("hub answered no instance session")
        # `expires` is on the hub's (wall) clock: take how long it lasts from the
        # wall clock and count that down on ours.
        lasts = max(0, min(expires - int(time.time()), 900))
        self._token, self._token_until = token, now + lasts
        return token

    def _authed(self, method, path, body=None):
        for attempt in (1, 2):
            token = self._session()
            try:
                return self._request(method, path, body, token)
            except CommunityError as exc:
                if attempt == 1 and isinstance(exc.__cause__, urllib.error.HTTPError) \
                        and exc.__cause__.code == 401:
                    self._token = ""        # the hub forgot it (restart): get another
                    continue
                raise

    # ------------------------------------------------------------- the list

    def publish(self, force=False):
        """Send the list if it changed or the heartbeat is due. True if sent."""
        with self.lock:
            current = self.players()
            if current is None:
                return False
            players = [{"uuid": p.get("uuid", ""), "name": p["name"], "bot": bool(p.get("bot"))}
                       for p in current]
            now = self.clock()
            if not force and players == self._sent and now - self._sent_at < BEAT:
                return False
            self._authed("POST", "/v2/community/presence", {"players": players})
            self._sent, self._sent_at = players, now
            self._board_at = 0.0            # our own line just changed
            return True

    def board(self):
        """{"you": instance, "servers": [...]} from the hub, cached a few seconds."""
        with self.lock:
            now = self.clock()
            if self._board is None or now - self._board_at > BOARD_CACHE:
                board = self._authed("GET", "/v2/community/board")
                if not isinstance(board, dict) or not isinstance(board.get("servers"), list):
                    raise CommunityError("hub answered no board")
                self._board, self._board_at = board, now
            return json.loads(json.dumps(self._board))

    # ------------------------------------------------------------ the thread

    def tick(self):
        try:
            self.publish()
            if self._failing:
                self.log("community: hub reachable again")
            self._failing = False
        except CommunityError as exc:
            if not self._failing:           # say it once, not every two seconds
                self.log("community: cannot tell the hub who is here (%s)" % exc)
            self._failing = True

    def start(self):
        def run():
            while not self._stop.wait(TICK):
                self.tick()
        self._thread = threading.Thread(target=run, name="w4ve-community", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
