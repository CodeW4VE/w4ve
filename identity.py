"""Local player authority: paired instances, short proofs, sessions and grants.

An issuer secret trusts that Minecraft instance to attest connected players.
Display names are not account links. Administrative mutation stays on the local
W4VE control plane; this module is never a public player HTTP service.
"""
import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
import uuid
import unicodedata


class IdentityDenied(Exception):
    pass


class IdentityForbidden(IdentityDenied):
    pass


class IdentityConflict(Exception):
    pass


class NameTaken(IdentityConflict):
    """Another server of the community already answers to that name."""


class IdentityThrottled(IdentityDenied):
    pass


# Six characters a person can read off one screen and type into another:
# no 0/O, no 1/I/L, and the dash in the middle is only for reading.
LINK_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
LINK_SIDES = ("minecraft", "discord")


def link_code(value):
    """The six characters of a code, whatever way somebody typed it."""
    if not isinstance(value, str) or len(value) > 32:
        raise ValueError("invalid link code")
    code = re.sub(r"[\s-]", "", value).upper()
    if len(code) != 6 or any(char not in LINK_ALPHABET for char in code):
        raise ValueError("invalid link code")
    return code


def discord_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,20}", value):
        raise ValueError("invalid discord account")
    return value


# Minecraft's own colour names. The order is MineWave's (smp aqua, cmp light
# purple, cmp2 red, mirror yellow), so a community that never picks one gets
# the look players already know, one colour per server.
SERVER_COLORS = ("aqua", "light_purple", "red", "yellow", "green", "gold", "blue",
                 "dark_aqua", "dark_purple", "dark_green", "dark_red", "white")


def server_color(value):
    if value not in SERVER_COLORS:
        raise ValueError("a server colour is one of: " + ", ".join(SERVER_COLORS))
    return value


def server_label(value):
    """What the [tag] in front of a line says; shorter than the name if wanted."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,11}", value):
        raise ValueError("a server label is 1-12 letters, digits, - or _")
    return value


def server_name(value):
    """What players call a server in a command: `/chat cmp off`."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,23}", value):
        raise ValueError("a server name is 1-24 lowercase letters, digits, - or _")
    return value


def account_name(value, maximum=64):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum
            or any(unicodedata.category(char).startswith("C") for char in value)):
        raise ValueError("invalid account name")
    return value.strip()


def key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        raise ValueError("invalid identity key")
    return value


def unpack(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("invalid proof encoding")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class Authority:
    PROOF_LIFETIME = 300
    SESSION_LIFETIME = 900
    CLOCK_SKEW = 30

    def __init__(self, path, clock=time.time):
        self.path, self.clock = Path(path), clock
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink():
            raise ValueError("authority database may not be a symlink")
        os.chmod(self.path.parent, 0o700)
        if not self.path.exists():
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
        os.chmod(self.path, 0o600)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS identity_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_communities (id TEXT PRIMARY KEY,revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_instances (
                    community TEXT NOT NULL,instance TEXT NOT NULL,secret TEXT NOT NULL,
                    enabled INTEGER NOT NULL,PRIMARY KEY(community,instance));
                CREATE TABLE IF NOT EXISTS identity_proofs (
                    community TEXT NOT NULL,instance TEXT NOT NULL,nonce TEXT NOT NULL,
                    expires INTEGER NOT NULL,PRIMARY KEY(community,instance,nonce));
                CREATE TABLE IF NOT EXISTS identity_sessions (
                    digest TEXT PRIMARY KEY,community TEXT NOT NULL,instance TEXT NOT NULL,
                    subject TEXT NOT NULL,name TEXT NOT NULL,audience TEXT NOT NULL,expires INTEGER NOT NULL,
                    connection TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS identity_grants (
                    community TEXT NOT NULL,audience TEXT NOT NULL,resource TEXT NOT NULL,
                    subject TEXT NOT NULL,operation TEXT NOT NULL,
                    PRIMARY KEY(community,audience,resource,subject,operation));
                CREATE TABLE IF NOT EXISTS identity_profiles (
                    community TEXT NOT NULL,subject TEXT NOT NULL,display_name TEXT NOT NULL,
                    bio TEXT NOT NULL,revision INTEGER NOT NULL,
                    PRIMARY KEY(community,subject));
                CREATE TABLE IF NOT EXISTS identity_blocked (
                    community TEXT NOT NULL,subject TEXT NOT NULL,PRIMARY KEY(community,subject));
                CREATE TABLE IF NOT EXISTS identity_bindings (
                    owner TEXT PRIMARY KEY,audience TEXT NOT NULL,community TEXT NOT NULL,
                    instance TEXT NOT NULL,resources TEXT NOT NULL,transport_initialized INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS identity_instance_sessions (
                    digest TEXT PRIMARY KEY,community TEXT NOT NULL,instance TEXT NOT NULL,
                    audience TEXT NOT NULL,expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_instance_resources (
                    community TEXT NOT NULL,instance TEXT NOT NULL,audience TEXT NOT NULL,resource TEXT NOT NULL,
                    PRIMARY KEY(community,instance,audience,resource));
                CREATE TABLE IF NOT EXISTS identity_links (
                    community TEXT NOT NULL,subject TEXT NOT NULL,minecraft_name TEXT NOT NULL,
                    discord_id TEXT NOT NULL,discord_name TEXT NOT NULL,linked_at INTEGER NOT NULL,
                    PRIMARY KEY(community,subject),UNIQUE(community,discord_id));
                CREATE TABLE IF NOT EXISTS identity_link_codes (
                    community TEXT NOT NULL,code TEXT NOT NULL,side TEXT NOT NULL,who TEXT NOT NULL,
                    name TEXT NOT NULL,expires INTEGER NOT NULL,PRIMARY KEY(community,code));
                CREATE TABLE IF NOT EXISTS identity_link_failures (
                    community TEXT NOT NULL,who TEXT NOT NULL,at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_instance_names (
                    community TEXT NOT NULL,instance TEXT NOT NULL,name TEXT NOT NULL,
                    PRIMARY KEY(community,instance),UNIQUE(community,name));
                CREATE TABLE IF NOT EXISTS identity_invites (
                    community TEXT NOT NULL,code TEXT PRIMARY KEY,audience TEXT NOT NULL,
                    resources TEXT NOT NULL,name TEXT NOT NULL,expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_invite_failures (at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS identity_instance_styles (
                    community TEXT NOT NULL,instance TEXT NOT NULL,color TEXT,label TEXT,
                    PRIMARY KEY(community,instance));
            """)
            db.execute("BEGIN IMMEDIATE")
            if "connection" not in {row[1] for row in db.execute("PRAGMA table_info(identity_sessions)")}:
                db.execute("ALTER TABLE identity_sessions ADD COLUMN connection TEXT NOT NULL DEFAULT ''")
            binding_columns = {row[1] for row in db.execute("PRAGMA table_info(identity_bindings)")}
            if "transport_initialized" not in binding_columns:
                db.execute("ALTER TABLE identity_bindings ADD COLUMN transport_initialized INTEGER NOT NULL DEFAULT 0")
            meta = dict(db.execute("SELECT key,value FROM identity_meta"))
            if meta and meta.get("schema") != "1":
                raise ValueError("unsupported identity schema")
            if not meta:
                db.executemany("INSERT INTO identity_meta VALUES (?,?)",
                               [("schema", "1"), ("epoch", secrets.token_hex(16))])

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _changed(self, db, community):
        db.execute("INSERT INTO identity_communities VALUES (?,1) ON CONFLICT(id) DO UPDATE SET revision=revision+1",
                   (community,))

    def register_instance(self, community, instance, secret=None, enabled=True):
        key(community)
        key(instance)
        if type(enabled) is not bool:
            raise ValueError("enabled must be boolean")
        secret = secrets.token_hex(32) if secret is None else secret
        if not isinstance(secret, str) or not 32 <= len(secret) <= 256:
            raise ValueError("pairing secret must have 32..256 characters")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO identity_instances VALUES (?,?,?,?) ON CONFLICT(community,instance) DO UPDATE SET secret=excluded.secret,enabled=excluded.enabled",
                       (community, instance, secret, int(enabled)))
            # Re-pair/rotation invalidates every session issued by this instance.
            db.execute("DELETE FROM identity_sessions WHERE community=? AND instance=?", (community, instance))
            db.execute("DELETE FROM identity_instance_sessions WHERE community=? AND instance=?", (community, instance))
            self._changed(db, community)
        return {"community": community, "instance": instance, "secret": secret, "enabled": enabled}

    @staticmethod
    def normalized_resources(resources):
        if not isinstance(resources, list) or not 1 <= len(resources) <= 64:
            raise ValueError("a bounded resource policy is required")
        normalized = []
        for resource in resources:
            if not isinstance(resource, dict) or set(resource) != {"id", "name", "operations"}:
                raise ValueError("invalid resource declaration")
            rid = key(resource["id"])
            name, operations = resource["name"], resource["operations"]
            if not isinstance(name, str) or not 1 <= len(name) <= 128:
                raise ValueError("invalid resource name")
            if not isinstance(operations, list) or not 1 <= len(operations) <= 64:
                raise ValueError("invalid resource operations")
            normalized.append({"id": rid, "name": name,
                               "operations": sorted(set(key(op) for op in operations))})
        if len({item["id"] for item in normalized}) != len(normalized):
            raise ValueError("duplicate resource")
        if len(json.dumps(normalized).encode("utf-8")) > 12288:
            raise ValueError("resource policy is too large")
        return normalized

    def provision_binding(self, owner, audience, resources):
        """Local operator setup. Existing policy/issuer revocations are never reset."""
        key(owner)
        key(audience)
        normalized = self.normalized_resources(resources)
        encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            binding = db.execute("SELECT * FROM identity_bindings WHERE owner=?", (owner,)).fetchone()
            if binding is not None:
                if binding["audience"] != audience or binding["resources"] != encoded:
                    raise ValueError("binding policy changed; explicit migration required")
                issuer = db.execute("SELECT * FROM identity_instances WHERE community=? AND instance=?",
                                    (binding["community"], binding["instance"])).fetchone()
                if issuer is None or not issuer["enabled"]:
                    raise ValueError("paired instance is disabled or missing")
                if not binding["transport_initialized"]:
                    # Explicit configure upgrades a pre-transport binding once.
                    # Later resource revocations remain untouched.
                    db.executemany("INSERT OR IGNORE INTO identity_instance_resources VALUES (?,?,?,?)",
                                   [(issuer["community"], issuer["instance"], audience, item["id"]) for item in normalized])
                    db.execute("UPDATE identity_bindings SET transport_initialized=1 WHERE owner=?", (owner,))
                    self._changed(db, issuer["community"])
                return {"community": issuer["community"], "instance": issuer["instance"],
                        "secret": issuer["secret"], "resources": normalized}
            community, instance, secret = "c_" + uuid.uuid4().hex, "i_" + uuid.uuid4().hex, secrets.token_hex(32)
            db.execute("INSERT INTO identity_instances VALUES (?,?,?,1)", (community, instance, secret))
            db.execute("INSERT INTO identity_bindings VALUES (?,?,?,?,?,1)",
                       (owner, audience, community, instance, encoded))
            for resource in normalized:
                db.execute("INSERT INTO identity_instance_resources VALUES (?,?,?,?)",
                           (community, instance, audience, resource["id"]))
                db.executemany("INSERT INTO identity_grants VALUES (?,?,?,?,?)",
                               [(community, audience, resource["id"], "*", op)
                                for op in resource["operations"]])
            self._changed(db, community)
            return {"community": community, "instance": instance, "secret": secret, "resources": normalized}

    def set_instance_resources(self, community, instance, audience, resources):
        for value in (community, instance, audience):
            key(value)
        if not isinstance(resources, list) or len(resources) > 64:
            raise ValueError("invalid instance resources")
        resources = sorted(set(key(resource) for resource in resources))
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM identity_instances WHERE community=? AND instance=?", (community, instance)).fetchone():
                raise ValueError("unknown paired instance")
            db.execute("DELETE FROM identity_instance_resources WHERE community=? AND instance=? AND audience=?", (community, instance, audience))
            db.executemany("INSERT INTO identity_instance_resources VALUES (?,?,?,?)",
                           [(community, instance, audience, resource) for resource in resources])
            db.execute("UPDATE identity_bindings SET transport_initialized=1 WHERE community=? AND instance=? AND audience=?",
                       (community, instance, audience))
            self._changed(db, community)

    def capture_bindings(self):
        """Internal boot snapshot, without issuer secrets or player sessions.

        A boot created before enrollment must not acquire an origin later.
        The authority epoch prevents relabeling after replacing its database.
        """
        with self._db() as db:
            db.execute("BEGIN")
            rows = db.execute("""SELECT b.owner,b.community,b.instance,b.audience
                FROM identity_bindings b JOIN identity_instances i
                ON i.community=b.community AND i.instance=b.instance
                WHERE i.enabled=1 ORDER BY b.owner LIMIT 65""").fetchall()
            if len(rows) > 64:
                raise ValueError("too many capture bindings")
            return {"epoch": db.execute("SELECT value FROM identity_meta WHERE key='epoch'").fetchone()[0],
                    "owners": {row["owner"]: {name: row[name] for name in ("community", "instance", "audience")}
                               for row in rows}}

    def authorize_captured_chat(self, captured, owner, resource):
        """Internal: authorize a journal lookup, never a caller-supplied actor.

        This returns no session or bearer credential. Leaving the game does
        not invalidate captured history; current blocks/sharing/grants do.
        """
        key(owner); key(resource)
        event, bindings = captured["event"], captured["bindings"]
        if event["kind"] != "player.chat" or not bindings:
            raise IdentityDenied("capture has no enrolled origin")
        origin = bindings["owners"].get(owner)
        if origin is None:
            raise IdentityDenied("capture has no enrolled origin")
        community, instance, audience = (origin[name] for name in ("community", "instance", "audience"))
        subject = "minecraft:" + event["data"]["uuid"]
        with self._db() as db:
            db.execute("BEGIN")
            epoch = db.execute("SELECT value FROM identity_meta WHERE key='epoch'").fetchone()[0]
            binding = db.execute("""SELECT b.community,b.instance,b.audience FROM identity_bindings b
                JOIN identity_instances i ON i.community=b.community AND i.instance=b.instance
                WHERE b.owner=? AND i.enabled=1""", (owner,)).fetchone()
            if epoch != bindings["epoch"] or binding is None or tuple(binding) != (community, instance, audience):
                raise IdentityDenied("capture origin is no longer available")
            shared = db.execute("""SELECT 1 FROM identity_instance_resources
                WHERE community=? AND instance=? AND audience=? AND resource=?""",
                                (community, instance, audience, resource)).fetchone()
            blocked = db.execute("SELECT 1 FROM identity_blocked WHERE community=? AND subject=?",
                                 (community, subject)).fetchone()
            operations = {row[0] for row in db.execute("""SELECT operation FROM identity_grants
                WHERE community=? AND audience=? AND resource=? AND subject IN (?, '*')""",
                                                       (community, audience, resource, subject))}
            return {"kind": "captured-chat", "community": community, "origin": instance,
                    "audience": audience, "subject": subject, "name": event["data"]["name"],
                    "connection": event["data"]["connection"], "resource": resource,
                    "allowed": shared is not None and blocked is None and {"chat.read", "chat.publish"} <= operations,
                    "policy_revision": self._revision(db, community)}

    def create_instance_session(self, proof, audience):
        """Typed issuer role: cannot be inspected or used as a player session."""
        key(audience)
        try:
            if not isinstance(proof, str) or len(proof) > 2048:
                raise ValueError()
            version, body, signature = proof.split(".")
            if version != "w4ve-instance1":
                raise ValueError()
            payload = json.loads(unpack(body))
            if not isinstance(payload, dict) or set(payload) != {"community", "instance", "audience", "issued", "expires", "nonce"}:
                raise ValueError()
            community, instance, nonce = key(payload["community"]), key(payload["instance"]), key(payload["nonce"])
            now, issued, expires = int(self.clock()), payload["issued"], payload["expires"]
            if (payload["audience"] != audience or type(issued) is not int or type(expires) is not int
                    or issued > now + self.CLOCK_SKEW or expires <= now or expires <= issued
                    or expires - issued > self.PROOF_LIFETIME):
                raise ValueError()
            received = unpack(signature)
        except (ValueError, TypeError, KeyError, UnicodeError):
            raise IdentityDenied("instance proof refused") from None
        token = secrets.token_urlsafe(32)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            issuer = db.execute("SELECT * FROM identity_instances WHERE community=? AND instance=? AND enabled=1", (community, instance)).fetchone()
            if issuer is None or not hmac.compare_digest(received, hmac.new(issuer["secret"].encode(),
                        (version + "." + body).encode(), hashlib.sha256).digest()):
                raise IdentityDenied("instance proof refused")
            db.execute("DELETE FROM identity_proofs WHERE expires<=?", (now,))
            db.execute("DELETE FROM identity_instance_sessions WHERE expires<=?", (now,))
            try:
                db.execute("INSERT INTO identity_proofs VALUES (?,?,?,?)", (community, instance, nonce, expires))
            except sqlite3.IntegrityError:
                raise IdentityDenied("instance proof refused") from None
            until = now + 300
            db.execute("INSERT INTO identity_instance_sessions VALUES (?,?,?,?,?)",
                       (hashlib.sha256(token.encode()).hexdigest(), community, instance, audience, until))
        return {"token": token, "expires": until}

    def _instance_session(self, db, token, audience):
        if not isinstance(token, str) or not 1 <= len(token) <= 128:
            raise IdentityDenied("instance session unavailable")
        row = db.execute("""SELECT s.* FROM identity_instance_sessions s JOIN identity_instances i
            ON s.community=i.community AND s.instance=i.instance
            WHERE s.digest=? AND s.audience=? AND s.expires>? AND i.enabled=1""",
                         (hashlib.sha256(token.encode()).hexdigest(), audience, int(self.clock()))).fetchone()
        if row is None:
            raise IdentityDenied("instance session unavailable")
        return row

    def inspect_instance(self, token, audience):
        key(audience)
        with self._db() as db:
            row = self._instance_session(db, token, audience)
            return {"kind": "instance", "community": row["community"], "instance": row["instance"],
                    "audience": row["audience"], "expires": row["expires"],
                    "policy_revision": self._revision(db, row["community"])}

    def instance_recipients(self, token, audience, resource, operation, players):
        """Trust a paired server's bounded connected roster, then apply live member ACL."""
        for value in (audience, resource, operation):
            key(value)
        if not isinstance(players, list) or len(players) > 100:
            raise ValueError("invalid connected roster")
        subjects = []
        for player in players:
            if not isinstance(player, str) or not re.fullmatch(r"[0-9a-f]{32}", player):
                raise ValueError("invalid connected player UUID")
            subjects.append("minecraft:" + player)
        with self._db() as db:
            row = self._instance_session(db, token, audience)
            resource_granted = db.execute("SELECT 1 FROM identity_instance_resources WHERE community=? AND instance=? AND audience=? AND resource=?",
                                          (row["community"], row["instance"], audience, resource)).fetchone()
            allowed = []
            if resource_granted:
                for subject in sorted(set(subjects)):
                    blocked = db.execute("SELECT 1 FROM identity_blocked WHERE community=? AND subject=?", (row["community"], subject)).fetchone()
                    grant = db.execute("SELECT 1 FROM identity_grants WHERE community=? AND audience=? AND resource=? AND operation=? AND subject IN (?, '*')",
                                       (row["community"], audience, resource, operation, subject)).fetchone()
                    if not blocked and grant:
                        allowed.append(subject[len("minecraft:"):])
            return {"players": allowed, "policy_revision": self._revision(db, row["community"])}

    def set_grants(self, community, audience, resource, subject, operations):
        for value in (community, audience, resource):
            key(value)
        if subject != "*":
            key(subject)
        if not isinstance(operations, list) or len(operations) > 64:
            raise ValueError("operations must be a bounded list")
        operations = sorted(set(key(item) for item in operations))
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM identity_grants WHERE community=? AND audience=? AND resource=? AND subject=?",
                       (community, audience, resource, subject))
            db.executemany("INSERT INTO identity_grants VALUES (?,?,?,?,?)",
                           [(community, audience, resource, subject, operation) for operation in operations])
            self._changed(db, community)

    @staticmethod
    def _binding_policy(db, owner, resource, subject):
        key(owner); key(resource)
        if subject != '*': key(subject)
        binding = db.execute('SELECT community,audience FROM identity_bindings WHERE owner=?', (owner,)).fetchone()
        if binding is None:
            raise ValueError('piece has no existing local pairing')
        community, audience = binding['community'], binding['audience']
        key(community); key(audience)
        direct = sorted(row[0] for row in db.execute('SELECT operation FROM identity_grants WHERE community=? AND audience=? AND resource=? AND subject=?',
                                                   (community, audience, resource, subject)))
        inherited = [] if subject == '*' else sorted(row[0] for row in db.execute("SELECT operation FROM identity_grants WHERE community=? AND audience=? AND resource=? AND subject='*'",
                                                                                 (community, audience, resource)))
        epoch_row = db.execute("SELECT value FROM identity_meta WHERE key='epoch'").fetchone()
        revision_row = db.execute('SELECT revision FROM identity_communities WHERE id=?', (community,)).fetchone()
        if epoch_row is None or revision_row is None: raise ValueError('incomplete stored policy')
        epoch, revision = epoch_row[0], revision_row[0]
        if (not isinstance(epoch, str) or not re.fullmatch('[0-9a-f]{32}', epoch)
                or type(revision) is not int or revision < 0 or len(direct) > 64 or len(inherited) > 64):
            raise ValueError('invalid stored policy')
        for operation in direct + inherited: key(operation)
        return {'owner': owner, 'community': community, 'audience': audience, 'resource': resource,
                'subject': subject, 'direct': direct, 'inherited': inherited,
                'effective': sorted(set(direct) | set(inherited)), 'revision': epoch + ':' + str(revision)}

    @staticmethod
    def read_binding_policy(path, owner, resource, subject):
        path = Path(path)
        if not path.is_file() or path.is_symlink():
            raise ValueError('existing regular identity database required; configure the piece first')
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN')
            schema = db.execute("SELECT value FROM identity_meta WHERE key='schema'").fetchone()
            if schema is None or schema[0] != '1': raise ValueError('unsupported identity schema')
            return Authority._binding_policy(db, owner, resource, subject)
        finally:
            db.close()

    def change_binding_grants(self, owner, resource, subject, operations, expected_revision):
        if not isinstance(operations, list) or len(operations) > 64:
            raise ValueError('operations must be a bounded list')
        operations = sorted(set(key(operation) for operation in operations))
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = self._binding_policy(db, owner, resource, subject)
            if previous['revision'] != expected_revision:
                raise IdentityConflict('policy changed after preview; review it again')
            if previous['direct'] != operations:
                db.execute('DELETE FROM identity_grants WHERE community=? AND audience=? AND resource=? AND subject=?',
                           (previous['community'], previous['audience'], resource, subject))
                db.executemany('INSERT INTO identity_grants VALUES (?,?,?,?,?)',
                    [(previous['community'], previous['audience'], resource, subject, operation) for operation in operations])
                self._changed(db, previous['community'])
            return self._binding_policy(db, owner, resource, subject)

    def set_blocked(self, community, subject, blocked):
        key(community)
        key(subject)
        if type(blocked) is not bool:
            raise ValueError("blocked must be boolean")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if blocked:
                db.execute("INSERT OR IGNORE INTO identity_blocked VALUES (?,?)", (community, subject))
                db.execute("DELETE FROM identity_sessions WHERE community=? AND subject=?", (community, subject))
            else:
                db.execute("DELETE FROM identity_blocked WHERE community=? AND subject=?", (community, subject))
            self._changed(db, community)

    def create_session(self, proof, audience):
        key(audience)
        if not isinstance(proof, str) or len(proof) > 2048:
            raise IdentityDenied("proof refused")
        try:
            version, body, signature = proof.split(".")
            if version != "w4ve1":
                raise ValueError("unknown proof")
            payload = json.loads(unpack(body).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("invalid proof")
            community, instance = key(payload["community"]), key(payload["instance"])
            if payload["audience"] != audience:
                raise ValueError("wrong audience")
            player = uuid.UUID(payload["uuid"]).hex
            connection = payload.get("connection", "")
            if not isinstance(connection, str) or (connection and not re.fullmatch(r"[0-9a-f]{32}", connection)):
                raise ValueError("invalid connection context")
            name, nonce = payload["name"], key(payload["nonce"])
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,16}", name):
                raise ValueError("invalid player name")
            issued, expires = payload["issued"], payload["expires"]
            if type(issued) is not int or type(expires) is not int:
                raise ValueError("invalid proof clock")
            now = int(self.clock())
            if (issued > now + self.CLOCK_SKEW or expires <= now or expires <= issued
                    or expires - issued > self.PROOF_LIFETIME):
                raise ValueError("expired or unbounded proof")
            mac = unpack(signature)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise IdentityDenied("proof refused") from None
        subject = "minecraft:" + player
        token = secrets.token_urlsafe(32)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            issuer = db.execute("SELECT secret,enabled FROM identity_instances WHERE community=? AND instance=?",
                                (community, instance)).fetchone()
            if issuer is None or not issuer["enabled"]:
                raise IdentityDenied("proof refused")
            expected = hmac.new(issuer["secret"].encode(), (version + "." + body).encode(), hashlib.sha256).digest()
            if not hmac.compare_digest(expected, mac):
                raise IdentityDenied("proof refused")
            if db.execute("SELECT 1 FROM identity_blocked WHERE community=? AND subject=?", (community, subject)).fetchone():
                raise IdentityDenied("account unavailable")
            db.execute("DELETE FROM identity_proofs WHERE expires<=?", (now,))
            db.execute("DELETE FROM identity_sessions WHERE expires<=?", (now,))
            try:
                db.execute("INSERT INTO identity_proofs VALUES (?,?,?,?)", (community, instance, nonce, expires))
            except sqlite3.IntegrityError:
                raise IdentityDenied("proof refused") from None
            until = now + self.SESSION_LIFETIME
            db.execute("INSERT INTO identity_sessions(digest,community,instance,subject,name,audience,expires,connection) VALUES (?,?,?,?,?,?,?,?)",
                       (hashlib.sha256(token.encode()).hexdigest(), community, instance, subject, name, audience, until, connection))
        return {"token": token, "expires": until}

    def _session(self, db, token, audience):
        if not isinstance(token, str) or not 1 <= len(token) <= 128:
            raise IdentityDenied("session unavailable")
        row = db.execute("""SELECT s.* FROM identity_sessions s JOIN identity_instances i
            ON i.community=s.community AND i.instance=s.instance
            WHERE s.digest=? AND s.audience=? AND s.expires>? AND i.enabled=1""",
                         (hashlib.sha256(token.encode()).hexdigest(), audience, int(self.clock()))).fetchone()
        if row is None:
            raise IdentityDenied("session unavailable")
        return row

    def _revision(self, db, community):
        epoch = db.execute("SELECT value FROM identity_meta WHERE key='epoch'").fetchone()[0]
        revision = db.execute("SELECT revision FROM identity_communities WHERE id=?", (community,)).fetchone()[0]
        return epoch + ":" + str(revision)

    def inspect(self, token, audience):
        key(audience)
        with self._db() as db:
            row = self._session(db, token, audience)
            return {"community": row["community"], "subject": row["subject"], "name": row["name"],
                    "connection": row["connection"],
                    "origin": row["instance"], "audience": row["audience"], "expires": row["expires"],
                    "policy_revision": self._revision(db, row["community"])}

    def authorize(self, token, audience, resource, operation):
        key(audience)
        key(resource)
        key(operation)
        with self._db() as db:
            row = self._session(db, token, audience)
            grant = db.execute("SELECT 1 FROM identity_grants WHERE community=? AND audience=? AND resource=? AND operation=? AND subject IN (?, '*')",
                               (row["community"], audience, resource, operation, row["subject"])).fetchone()
            return {"allowed": grant is not None, "policy_revision": self._revision(db, row["community"])}

    def own_profile(self, token, audience, *, update=None, revision=None):
        """Editable community presentation; never changes verified account claims.

        Deliberately self-only. Reading another player's profile or claiming an
        external account requires a separate privacy/proof contract.
        """
        key(audience)
        if update is not None:
            if (not isinstance(update, dict) or set(update) != {'display_name', 'bio'}
                    or type(revision) is not int or not 0 <= revision < 2 ** 31 - 1):
                raise ValueError('invalid profile update')
            for field, maximum in (('display_name', 48), ('bio', 500)):
                value = update[field]
                if (not isinstance(value, str) or len(value) > maximum
                        or any(unicodedata.category(char).startswith('C') and not (field == 'bio' and char == '\n') for char in value)):
                    raise ValueError('invalid profile text')
            update = {field: value.strip() for field, value in update.items()}
        elif revision is not None:
            raise ValueError('revision requires a profile update')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE' if update is not None else 'BEGIN')
            session = self._session(db, token, audience)
            operation = 'profile.edit' if update is not None else 'profile.read'
            grant = db.execute("SELECT 1 FROM identity_grants WHERE community=? AND audience=? AND resource='profile:self' AND operation=? AND subject IN (?, '*')",
                               (session['community'], audience, operation, session['subject'])).fetchone()
            if grant is None:
                raise IdentityForbidden('profile operation not granted')
            row = db.execute('SELECT display_name,bio,revision FROM identity_profiles WHERE community=? AND subject=?',
                             (session['community'], session['subject'])).fetchone()
            profile = dict(row) if row else {'display_name': '', 'bio': '', 'revision': 0}
            if update is not None:
                if revision != profile['revision']:
                    raise IdentityConflict('profile revision changed')
                profile = {**update, 'revision': revision + 1}
                db.execute('INSERT INTO identity_profiles VALUES (?,?,?,?,?) ON CONFLICT(community,subject) DO UPDATE SET display_name=excluded.display_name,bio=excluded.bio,revision=excluded.revision',
                           (session['community'], session['subject'], profile['display_name'], profile['bio'], profile['revision']))
            return {'community': session['community'], 'subject': session['subject'],
                    'account_name': session['name'], **profile}

    # ---------------------------------------------------------- account links
    #
    # A Minecraft account and a Discord account belong to the same person when
    # that person proves both in the same ten minutes: a code asked for on one
    # side and typed on the other. The Minecraft side is proven by the paired
    # server the player is connected to (a session); the Discord side by the
    # service that holds the community's bot token, which is the only thing
    # Discord tells who ran a command. No administrator is involved, and an IGN
    # somebody typed into a profile is never one of the two halves.

    LINK_CODE_LIFETIME = 600
    LINK_ATTEMPTS = 5

    def _known_community(self, db, community):
        key(community)
        if db.execute("SELECT 1 FROM identity_communities WHERE id=?", (community,)).fetchone() is None:
            raise IdentityDenied("community unavailable")

    def _new_link_code(self, db, community, side, who, name):
        now = int(self.clock())
        db.execute("DELETE FROM identity_link_codes WHERE expires<=?", (now,))
        # One live code per account and side: asking again replaces it, so a
        # code shown an hour ago in a chat log is worth nothing.
        db.execute("DELETE FROM identity_link_codes WHERE community=? AND side=? AND who=?",
                   (community, side, who))
        for _ in range(16):
            code = "".join(secrets.choice(LINK_ALPHABET) for _ in range(6))
            try:
                db.execute("INSERT INTO identity_link_codes VALUES (?,?,?,?,?,?)",
                           (community, code, side, who, name, now + self.LINK_CODE_LIFETIME))
            except sqlite3.IntegrityError:
                continue
            return {"code": code[:3] + "-" + code[3:], "expires": now + self.LINK_CODE_LIFETIME,
                    "side": side}
        raise IdentityConflict("no free link code")

    def _redeem_link_code(self, db, community, code, side, who):
        """The other side's code, spent; or a refusal that counts as a try."""
        now = int(self.clock())
        db.execute("DELETE FROM identity_link_failures WHERE at<=?", (now - self.LINK_CODE_LIFETIME,))
        tries = db.execute("SELECT COUNT(*) FROM identity_link_failures WHERE community=? AND who=?",
                           (community, who)).fetchone()[0]
        if tries >= self.LINK_ATTEMPTS:
            raise IdentityThrottled("too many link attempts")
        try:
            wanted = link_code(code)
        except ValueError:
            wanted = None
        row = None if wanted is None else db.execute(
            "SELECT * FROM identity_link_codes WHERE community=? AND code=? AND side=? AND expires>?",
            (community, wanted, side, now)).fetchone()
        if row is None:
            db.execute("INSERT INTO identity_link_failures VALUES (?,?,?)", (community, who, now))
            # Kept even though the request fails: a refusal that rolled back
            # its own count would make guessing free.
            db.commit()
            raise IdentityDenied("link code refused")
        db.execute("DELETE FROM identity_link_codes WHERE community=? AND code=?", (community, wanted))
        return row

    def _store_link(self, db, community, subject, minecraft_name, discord_id, discord_name):
        if db.execute("SELECT 1 FROM identity_blocked WHERE community=? AND subject=?",
                      (community, subject)).fetchone():
            raise IdentityDenied("account unavailable")
        # Whoever proves both halves now wins over an older link on either
        # side: re-linking after changing accounts needs nobody's help. What
        # it took away is said, so the account that lost it can be told.
        replaced = [{"minecraft_name": row["minecraft_name"], "subject": row["subject"],
                     "discord_id": row["discord_id"], "discord_name": row["discord_name"]}
                    for row in db.execute(
                        "SELECT * FROM identity_links WHERE community=? AND (subject=? OR discord_id=?)",
                        (community, subject, discord_id))
                    if (row["subject"], row["discord_id"]) != (subject, discord_id)]
        db.execute("DELETE FROM identity_links WHERE community=? AND (subject=? OR discord_id=?)",
                   (community, subject, discord_id))
        now = int(self.clock())
        db.execute("INSERT INTO identity_links VALUES (?,?,?,?,?,?)",
                   (community, subject, minecraft_name, discord_id, discord_name, now))
        db.execute("DELETE FROM identity_link_codes WHERE community=? AND who IN (?,?)",
                   (community, subject, discord_id))
        self._changed(db, community)
        return {"community": community, "subject": subject, "minecraft_name": minecraft_name,
                "discord_id": discord_id, "discord_name": discord_name, "linked_at": now,
                "replaced": replaced}

    def link_code_for_player(self, token, audience):
        key(audience)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self._session(db, token, audience)
            return self._new_link_code(db, session["community"], "minecraft",
                                       session["subject"], session["name"])

    def link_code_for_discord(self, community, discord_id, discord_name):
        discord_key(discord_id)
        name = account_name(discord_name)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._known_community(db, community)
            return self._new_link_code(db, community, "discord", discord_id, name)

    def link_confirm_player(self, token, audience, code):
        """A player in game types the code the bot gave them in Discord."""
        key(audience)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self._session(db, token, audience)
            row = self._redeem_link_code(db, session["community"], code, "discord", session["subject"])
            return self._store_link(db, session["community"], session["subject"], session["name"],
                                    row["who"], row["name"])

    def link_confirm_discord(self, community, code, discord_id, discord_name):
        """Somebody in Discord types the code the game gave them."""
        discord_key(discord_id)
        name = account_name(discord_name)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._known_community(db, community)
            row = self._redeem_link_code(db, community, code, "minecraft", discord_id)
            return self._store_link(db, community, row["who"], row["name"], discord_id, name)

    def _link_row(self, db, community, column, value):
        row = db.execute(f"SELECT * FROM identity_links WHERE community=? AND {column}=?",
                         (community, value)).fetchone()
        return ({"linked": True, "minecraft_name": row["minecraft_name"], "subject": row["subject"],
                 "discord_id": row["discord_id"], "discord_name": row["discord_name"],
                 "linked_at": row["linked_at"]} if row else {"linked": False})

    def link_status_player(self, token, audience):
        key(audience)
        with self._db() as db:
            session = self._session(db, token, audience)
            return {"community": session["community"],
                    **self._link_row(db, session["community"], "subject", session["subject"])}

    def link_status_discord(self, community, discord_id):
        discord_key(discord_id)
        with self._db() as db:
            self._known_community(db, community)
            return {"community": community, **self._link_row(db, community, "discord_id", discord_id)}

    def unlink_player(self, token, audience):
        key(audience)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self._session(db, token, audience)
            old = db.execute("SELECT discord_id FROM identity_links WHERE community=? AND subject=?",
                             (session["community"], session["subject"])).fetchone()
            removed = db.execute("DELETE FROM identity_links WHERE community=? AND subject=?",
                                 (session["community"], session["subject"])).rowcount
            self._cancel_link_codes(db, session["community"], session["subject"],
                                    old["discord_id"] if old else None)
            if removed:
                self._changed(db, session["community"])
            return {"removed": bool(removed)}

    def unlink_discord(self, community, discord_id):
        discord_key(discord_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._known_community(db, community)
            old = db.execute("SELECT subject FROM identity_links WHERE community=? AND discord_id=?",
                             (community, discord_id)).fetchone()
            removed = db.execute("DELETE FROM identity_links WHERE community=? AND discord_id=?",
                                 (community, discord_id)).rowcount
            self._cancel_link_codes(db, community, old["subject"] if old else None, discord_id)
            if removed:
                self._changed(db, community)
            return {"removed": bool(removed)}

    @staticmethod
    def _cancel_link_codes(db, community, subject, discord_id):
        """Unlinking is a decision: no code still in flight may undo it.

        Both halves go, the one who unlinked and the account they were tied
        to, because either code could tie them again without the owner of
        the other side doing anything.
        """
        if subject:
            db.execute("DELETE FROM identity_link_codes WHERE community=? AND side='minecraft' AND who=?",
                       (community, subject))
        if discord_id:
            db.execute("DELETE FROM identity_link_codes WHERE community=? AND side='discord' AND who=?",
                       (community, discord_id))

    def links(self, community, subjects=(), discord_ids=()):
        """Who is who, for a service that has to answer it many times at once.

        Bounded on purpose: this is a lookup for the players in front of the
        caller (a mention list, a permission check), not an export.
        """
        if (not isinstance(subjects, (list, tuple)) or not isinstance(discord_ids, (list, tuple))
                or len(subjects) + len(discord_ids) > 500):
            raise ValueError("invalid link lookup")
        subjects = [key(value) for value in subjects]
        discord_ids = [discord_key(value) for value in discord_ids]
        with self._db() as db:
            self._known_community(db, community)
            rows = []
            for column, values in (("subject", subjects), ("discord_id", discord_ids)):
                if values:
                    marks = ",".join("?" * len(values))
                    rows += db.execute(
                        f"SELECT * FROM identity_links WHERE community=? AND {column} IN ({marks})",
                        (community, *values)).fetchall()
            seen, out = set(), []
            for row in rows:
                if row["subject"] not in seen:
                    seen.add(row["subject"])
                    out.append({"subject": row["subject"], "minecraft_name": row["minecraft_name"],
                                "discord_id": row["discord_id"], "discord_name": row["discord_name"],
                                "linked_at": row["linked_at"]})
            return {"community": community, "links": out,
                    "policy_revision": self._revision(db, community)}


    # --------------------------------------------------------- community servers
    #
    # A community is several Minecraft servers around one hub. The first one
    # is paired locally; every other one joins with a one-time code the admin
    # of the first one hands over, so nobody copies a secret or an ID between
    # machines. Each server has a name people can type (`smp`, `cmp`), because
    # `i_3f9c...` is not something anybody says in a chat command.

    INVITE_LIFETIME = 1800
    INVITE_ATTEMPTS = 20

    def name_instance(self, community, instance, name):
        key(community)
        key(instance)
        server_name(name)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM identity_instances WHERE community=? AND instance=?",
                          (community, instance)).fetchone() is None:
                raise IdentityDenied("instance unavailable")
            taken = db.execute("SELECT instance FROM identity_instance_names WHERE community=? AND name=?",
                               (community, name)).fetchone()
            if taken is not None and taken["instance"] != instance:
                raise NameTaken("another server already has that name")
            db.execute("INSERT INTO identity_instance_names VALUES (?,?,?) ON CONFLICT(community,instance) "
                       "DO UPDATE SET name=excluded.name", (community, instance, name))
            self._changed(db, community)
        return {"community": community, "instance": instance, "name": name}

    def community_servers(self, community):
        with self._db() as db:
            self._known_community(db, community)
            rows = db.execute("""SELECT i.instance,i.enabled,n.name,s.color,s.label FROM identity_instances i
                LEFT JOIN identity_instance_names n ON n.community=i.community AND n.instance=i.instance
                LEFT JOIN identity_instance_styles s ON s.community=i.community AND s.instance=i.instance
                WHERE i.community=? ORDER BY i.rowid""", (community,)).fetchall()
            # Default colours follow the order servers joined in, and skip the
            # ones somebody already chose, so two servers never look alike
            # until somebody decides they should.
            chosen = {row["color"] for row in rows if row["color"]}
            free = iter([color for color in SERVER_COLORS if color not in chosen] + list(SERVER_COLORS) * 4)
            servers = []
            for row in rows:
                name = row["name"] or row["instance"]
                servers.append({"instance": row["instance"], "name": name, "enabled": bool(row["enabled"]),
                                "color": row["color"] or next(free), "label": row["label"] or name})
            servers.sort(key=lambda server: (server["name"] == server["instance"], server["name"], server["instance"]))
            return {"community": community, "servers": servers}

    def style_instance(self, community, instance, color=None, label=None):
        """The colour and [label] other servers show in front of its lines."""
        key(community)
        key(instance)
        if color is not None:
            server_color(color)
        if label is not None:
            server_label(label)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM identity_instances WHERE community=? AND instance=?",
                          (community, instance)).fetchone() is None:
                raise IdentityDenied("instance unavailable")
            db.execute("""INSERT INTO identity_instance_styles VALUES (?,?,?,?)
                ON CONFLICT(community,instance) DO UPDATE SET
                color=COALESCE(excluded.color,color), label=COALESCE(excluded.label,label)""",
                       (community, instance, color, label))
            self._changed(db, community)
        return {"community": community, "instance": instance, "color": color, "label": label}

    def invite_server(self, owner, name):
        """A one-time code to add another server to the community of `owner`."""
        key(owner)
        server_name(name)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            binding = db.execute("SELECT * FROM identity_bindings WHERE owner=?", (owner,)).fetchone()
            if binding is None:
                raise IdentityDenied("this service is not paired yet")
            if db.execute("SELECT 1 FROM identity_instance_names WHERE community=? AND name=?",
                          (binding["community"], name)).fetchone():
                raise NameTaken("another server already has that name")
            now = int(self.clock())
            db.execute("DELETE FROM identity_invites WHERE expires<=?", (now,))
            part = lambda: "".join(secrets.choice(LINK_ALPHABET) for _ in range(4))
            code = "W4-" + part() + "-" + part()
            db.execute("INSERT INTO identity_invites VALUES (?,?,?,?,?,?)",
                       (binding["community"], code, binding["audience"], binding["resources"],
                        name, now + self.INVITE_LIFETIME))
            return {"code": code, "name": name, "community": binding["community"],
                    "expires": now + self.INVITE_LIFETIME}

    def join_server(self, code):
        """Spend an invite: a new paired instance, its issuer secret, its name.

        The code is the whole authorization, so it is long, single use, short
        lived, and guessing is capped for everybody at once: a joining server
        has no identity yet to count its tries against.
        """
        now = int(self.clock())
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM identity_invite_failures WHERE at<=?", (now - 600,))
            if db.execute("SELECT COUNT(*) FROM identity_invite_failures").fetchone()[0] >= self.INVITE_ATTEMPTS:
                raise IdentityThrottled("too many join attempts")
            wanted = code.strip().upper() if isinstance(code, str) and len(code) <= 32 else ""
            row = db.execute("SELECT * FROM identity_invites WHERE code=? AND expires>?", (wanted, now)).fetchone()
            if row is None:
                db.execute("INSERT INTO identity_invite_failures VALUES (?)", (now,))
                db.commit()
                raise IdentityDenied("join code refused")
            db.execute("DELETE FROM identity_invites WHERE code=?", (wanted,))
            if db.execute("SELECT 1 FROM identity_instance_names WHERE community=? AND name=?",
                          (row["community"], row["name"])).fetchone():
                raise NameTaken("another server already has that name")
            instance, secret = "i_" + uuid.uuid4().hex, secrets.token_hex(32)
            db.execute("INSERT INTO identity_instances VALUES (?,?,?,1)", (row["community"], instance, secret))
            db.execute("INSERT INTO identity_instance_names VALUES (?,?,?)", (row["community"], instance, row["name"]))
            resources = json.loads(row["resources"])
            db.executemany("INSERT OR IGNORE INTO identity_instance_resources VALUES (?,?,?,?)",
                           [(row["community"], instance, row["audience"], item["id"]) for item in resources])
            self._changed(db, row["community"])
            return {"community": row["community"], "instance": instance, "secret": secret,
                    "name": row["name"], "audience": row["audience"], "resources": resources}
