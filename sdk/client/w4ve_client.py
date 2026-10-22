"""Talking to W4VE from something that is not W4VE.

One file, standard library only, no install. It exists so an integrator does
not have to learn that HTTP over a Unix socket needs a custom connection class,
which is the only genuinely awkward part of this API and has nothing to do with
what they came here to do.

    from w4ve_client import W4VE

    w4ve = W4VE("/path/to/server")        # the local socket
    print(w4ve.status()["processes"])
    w4ve.command("say hello")

Or against a port, which needs a token:

    w4ve = W4VE(address="127.0.0.1:8790", token="...")

Everything raises `W4VEError` with the reason rather than returning something
that has to be checked, because a client that forgets to check is a client that
reports success while nothing happened.
"""

import http.client
import json
import socket
import time
from pathlib import Path

__all__ = ["W4VE", "W4VEError", "Denied", "NotRunning"]


class W4VEError(Exception):
    """Something went wrong, and the message says what."""
    def __init__(self, message, *, status=None):
        super().__init__(message)
        self.status = status


class Denied(W4VEError):
    """The token is missing, wrong, or not allowed to do that."""


class NotRunning(W4VEError):
    """There is no guardian to ask. Different from being refused."""


class _UnixConnection(http.client.HTTPConnection):
    """HTTP over a Unix socket. The one awkward bit, hidden here."""

    def __init__(self, path, timeout=30):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class W4VE:
    """One W4VE, local or over a port."""

    def __init__(self, root=None, address=None, token="", timeout=30):
        if not root and not address:
            raise W4VEError("say where: a server folder, or an address")
        self.root = Path(root).resolve() if root else None
        self.address = address
        self.token = token
        self.timeout = timeout

    # ------------------------------------------------------------- plumbing

    def _connect(self):
        if self.address:
            host, _, port = self.address.partition(":")
            return http.client.HTTPConnection(host or "127.0.0.1",
                                              int(port or 8790),
                                              timeout=self.timeout)
        path = self.root / "w4ve" / "run" / "api.sock"
        if not path.exists():
            raise NotRunning("no API at %s: is `w4ve run` going, and is the "
                             "api turned on in w4ve.toml?" % path)
        return _UnixConnection(str(path), timeout=self.timeout)

    def call(self, method, path, body=None):
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection = self._connect()
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            code = response.status
        except (OSError, http.client.HTTPException) as exc:
            raise NotRunning("could not reach W4VE: %s" % exc)
        finally:
            connection.close()
        try:
            answer = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise W4VEError("W4VE answered something that is not JSON")
        if code in (401, 403):
            raise Denied(answer.get("error", "not allowed"), status=code)
        if code >= 400 or not answer.get("ok", True):
            raise W4VEError(answer.get("error") or "W4VE said no", status=code)
        return answer

    # --------------------------------------------------------------- asking

    def game_source_status(self):
        """Producer capability only; cannot use an operator/player token."""
        return self.call("POST", "/v1/game/source/status", {})

    def game_source_append(self, event):
        return self.call("POST", "/v1/game/source/append", event)

    def game_events(self, cursor=0, *, epoch="", limit=100, chat=False):
        """Read typed captures with an event-reader grant; chat needs its own grant."""
        return self.call("POST", "/v1/game/events/poll", {
            "cursor": cursor, "epoch": epoch, "limit": limit, "chat": chat})

    def identity_health(self):
        """Probe the identity service using its scoped service credential."""
        return self.call("POST", "/v1/identity/health", {})

    def game_event_authorize_chat(self, epoch, boot, event_id, owner, resource):
        """Resolve a captured chat reference with current sharing/player grants.

        Requires the chat reader scope. The response is not a player session.
        """
        return self.call("POST", "/v1/game/events/authorize-chat", {
            "epoch": epoch, "boot": boot, "id": event_id, "owner": owner, "resource": resource})

    def identity_instance_session(self, proof, audience):
        return self.call("POST", "/v1/identity/instance-session", {"proof": proof, "audience": audience})

    def identity_instance_inspect(self, session, audience):
        return self.call("POST", "/v1/identity/instance-inspect", {"session": session, "audience": audience})

    def identity_instance_recipients(self, session, audience, resource, operation, players):
        return self.call("POST", "/v1/identity/instance-recipients", {"session": session, "audience": audience,
                         "resource": resource, "operation": operation, "players": players})

    def hello(self):
        """What this is and what it can do. The only route with no token."""
        return self.call("GET", "/v1/hello")

    def status(self):
        return self.call("GET", "/v1/status")

    def processes(self):
        return self.call("GET", "/v1/processes")["processes"]

    def plugins(self):
        return self.call("GET", "/v1/plugins")

    def pieces(self):
        return self.call("GET", "/v1/pieces")["pieces"]

    def journal(self):
        return self.call("GET", "/v1/journal")["lines"]

    # --------------------------------------------------------------- doing

    def command(self, text, process="server"):
        """Run something on the console. Returns whatever came back."""
        return self.call("POST", "/v1/command",
                         {"command": text, "process": process})

    def start(self, process="server"):
        return self.call("POST", "/v1/server/start", {"process": process})

    def stop(self, process="server"):
        return self.call("POST", "/v1/server/stop", {"process": process})

    def reload_plugin(self, plugin):
        return self.call("POST", "/v1/plugins/reload", {"plugin": plugin})

    # ----------------------------------------------------------------- jobs

    def start_job(self, command, process="server", until=None, timeout=None):
        """Ask for something that takes minutes. Comes back with an id, now.

        `until` is a regular expression: the first console line that matches
        it ends the job. Without one, the job collects lines until `timeout`
        and that is the answer.
        """
        body = {"command": command, "process": process}
        if until:
            body["until"] = until
        if timeout:
            body["timeout"] = timeout
        return self.call("POST", "/v1/jobs", body)

    def job(self, job_id):
        """How that job is going, and every line it has collected."""
        return self.call("GET", "/v1/jobs/" + str(job_id))

    def jobs(self):
        return self.call("GET", "/v1/jobs")["jobs"]

    def cancel_job(self, job_id):
        """Stop listening. The server carries on: it cannot be un-asked."""
        return self.call("POST", "/v1/jobs/%s/cancel" % job_id)

    def wait_for_job(self, job_id, every=1.0, timeout=None):
        """Poll until it finishes, and hand back the finished job.

        A convenience for scripts. Anything with a screen to draw should poll
        on its own clock instead of blocking in here.
        """
        started = time.time()
        while True:
            answer = self.job(job_id)
            if answer.get("state") != "running":
                return answer
            if timeout is not None and time.time() - started > timeout:
                raise W4VEError("job %s is still running after %ds"
                                % (job_id, timeout))
            time.sleep(every)

    # ---------------------------------------------------------- player identity

    def identity_session(self, proof, audience):
        return self.call("POST", "/v1/identity/session", {"proof": proof, "audience": audience})

    def identity_inspect(self, session, audience):
        return self.call("POST", "/v1/identity/inspect", {"session": session, "audience": audience})

    def identity_profile(self, session, audience):
        return self.call("POST", "/v1/identity/profile", {"session": session, "audience": audience})

    def identity_update_profile(self, session, audience, profile, revision):
        return self.call("POST", "/v1/identity/profile-update",
                         {"session": session, "audience": audience, "profile": profile, "revision": revision})

    def identity_authorize(self, session, audience, resource, operation):
        return self.call("POST", "/v1/identity/authorize",
                         {"session": session, "audience": audience, "resource": resource, "operation": operation})

    # ------------------------------------------------------------ account links
    #
    # One side asks for a code, the other types it. The player side goes with a
    # player session; the Discord side is vouched for by the calling service,
    # which holds the bot token and is the only thing Discord tells who it was.

    def identity_link_code(self, session, audience):
        return self.call("POST", "/v1/identity/link-code", {"session": session, "audience": audience})

    def identity_link_confirm(self, session, audience, code):
        return self.call("POST", "/v1/identity/link-confirm",
                         {"session": session, "audience": audience, "code": code})

    def identity_link_status(self, session, audience):
        return self.call("POST", "/v1/identity/link-status", {"session": session, "audience": audience})

    def identity_unlink(self, session, audience):
        return self.call("POST", "/v1/identity/unlink", {"session": session, "audience": audience})

    def identity_discord_link_code(self, community, discord_id, discord_name):
        return self.call("POST", "/v1/identity/discord-link-code",
                         {"community": community, "discord_id": discord_id, "discord_name": discord_name})

    def identity_discord_link_confirm(self, community, code, discord_id, discord_name):
        return self.call("POST", "/v1/identity/discord-link-confirm",
                         {"community": community, "code": code, "discord_id": discord_id,
                          "discord_name": discord_name})

    def identity_discord_link_status(self, community, discord_id):
        return self.call("POST", "/v1/identity/discord-link-status",
                         {"community": community, "discord_id": discord_id})

    def identity_discord_unlink(self, community, discord_id):
        return self.call("POST", "/v1/identity/discord-unlink",
                         {"community": community, "discord_id": discord_id})

    # ---------------------------------------------------------- community servers

    def identity_invite_server(self, owner, name):
        return self.call("POST", "/v1/identity/invite-server", {"owner": owner, "name": name})

    def identity_name_server(self, community, instance, name):
        return self.call("POST", "/v1/identity/name-server",
                         {"community": community, "instance": instance, "name": name})

    def identity_style_server(self, community, instance, color=None, label=None):
        body = {"community": community, "instance": instance}
        if color is not None:
            body["color"] = color
        if label is not None:
            body["label"] = label
        return self.call("POST", "/v1/identity/style-server", body)

    def identity_servers(self, community):
        return self.call("POST", "/v1/identity/servers", {"community": community})

    def identity_join_server(self, code):
        return self.call("POST", "/v1/identity/join-server", {"code": code})

    def identity_links(self, community, subjects=(), discord_ids=()):
        return self.call("POST", "/v1/identity/links",
                         {"community": community, "subjects": list(subjects),
                          "discord_ids": list(discord_ids)})

    # ------------------------------------------------------------ shortcuts

    def running(self):
        """Is the server up? A convenience, and the question people ask."""
        try:
            for process in self.processes():
                if process.get("name") == "server":
                    return process.get("state") == "running"
        except NotRunning:
            return False
        return False
