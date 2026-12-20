"""Tests for fixes.py: known problems said with a code, the cause and the fix.

Every case here is something a from-scratch install on a clean Ubuntu VPS
really hit on 20-dic-2026 (see the docstring of fixes.py).
"""
import http.server
import json
import os
import re
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import fixes  # noqa: E402
import w4ve  # noqa: E402


def fake_server(root, http=None, public_url=None):
    config = {"http": http or {}, "settings": {}}
    if public_url:
        config["settings"]["wavechat-server"] = {"public_url": public_url}
    return SimpleNamespace(root=Path(root), config=config)


ROUTES = {
    "hello": {"path": "/hello", "proxy": "127.0.0.1:8792", "exact": True},
    "api": {"path": "/v1/api/", "proxy": "127.0.0.1:8792", "max_body": "8m"},
    "media": {"path": "/v1/media/", "serve": "w4ve/storage/media", "cache": "immutable"},
}


class CaddyfileTests(unittest.TestCase):
    def test_no_block_opens_and_closes_on_one_line(self):
        # Caddy 2.6: "Unexpected next token after '{' on same line".
        with tempfile.TemporaryDirectory() as root:
            server = fake_server(root, ROUTES)
            text = w4ve.render_caddy(server, w4ve.http_routes(server))
        for line in text.splitlines():
            if line.strip().startswith("#"):
                continue
            self.assertFalse(re.search(r"\{\s*\S.*\}", line), line)
        self.assertIn("request_body {", text)
        self.assertIn("max_size 8m", text)
        self.assertEqual(text.count("{"), text.count("}"))

    def test_an_https_address_gives_the_whole_site_block(self):
        with tempfile.TemporaryDirectory() as root:
            server = fake_server(root, ROUTES, "https://chat.example.com")
            text = w4ve.render_caddy(server, w4ve.http_routes(server))
        lines = [l for l in text.splitlines() if l and not l.startswith("#")]
        self.assertEqual(lines[0], "chat.example.com {")
        self.assertEqual(lines[-1], "}")
        self.assertEqual(text.count("{"), text.count("}"))
        # Tabs, as `caddy fmt` writes them (spaces make Caddy warn on reload),
        # and a real 404 for anything that is not a route (not an empty 200).
        self.assertIn("\n\thandle /hello {", text)
        self.assertIn('respond "Not here" 404', text)
        self.assertFalse([l for l in text.splitlines() if l.startswith("    ")])

    def test_an_http_address_keeps_the_inside_only(self):
        with tempfile.TemporaryDirectory() as root:
            server = fake_server(root, ROUTES, "http://chat.example.com")
            text = w4ve.render_caddy(server, w4ve.http_routes(server))
        self.assertNotIn("chat.example.com {", text)


@unittest.skipIf(os.name != "posix", "file modes")
class PermissionTests(unittest.TestCase):
    def test_a_private_home_is_found_and_the_fix_names_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "ana"
            folder = home / "server" / "w4ve" / "storage" / "media"
            folder.mkdir(parents=True)
            os.chmod(tmp, 0o755)
            os.chmod(home, 0o750)              # what Ubuntu 24.04 does
            server = fake_server(home / "server", ROUTES)
            found = fixes.check_permissions(server, w4ve.http_routes(server))
            self.assertEqual([f.code for f in found], ["HTTP-PERM"])
            self.assertIn(str(home), found[0].fix)
            self.assertIn("chmod o+x", found[0].fix)
            self.assertIsNotNone(found[0].apply)
            found[0].apply()
            self.assertTrue(home.stat().st_mode & stat.S_IXOTH)
            self.assertFalse(home.stat().st_mode & stat.S_IROTH)  # still not listable
            self.assertEqual(fixes.check_permissions(server, w4ve.http_routes(server)), [])

    def test_proxied_routes_need_no_folder_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o700)
            routes = {k: v for k, v in ROUTES.items() if "proxy" in v}
            server = fake_server(tmp, routes)
            self.assertEqual(fixes.check_permissions(server, w4ve.http_routes(server)), [])


class _Site(http.server.BaseHTTPRequestHandler):
    """A tiny web server: folders from `root`, JSON for proxied paths, or 403s."""
    root = None
    deny_files = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/v1/media/"):
            if self.deny_files:
                return self._send(403, "text/html", b"<h1>403</h1>")
            target = Path(self.root) / "w4ve/storage/media" / self.path.rsplit("/", 1)[1]
            if target.is_file():
                return self._send(200, "text/plain", target.read_bytes())
            return self._send(404, "text/html", b"<h1>404</h1>")
        if self.path in ("/hello", "/v1/api/"):
            return self._send(404 if self.path != "/hello" else 200, "application/json", b'{"detail":"Not Found"}')
        return self._send(200, "text/plain", b"")

    def _send(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LiveRouteTests(unittest.TestCase):
    def serve(self, root, deny):
        handler = type("Site", (_Site,), {"root": root, "deny_files": deny})
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"http://127.0.0.1:{httpd.server_address[1]}"

    def test_every_route_answers(self):
        with tempfile.TemporaryDirectory() as root:
            base = self.serve(root, deny=False)
            server = fake_server(root, ROUTES, base)
            _base, results = fixes.check_routes(server, w4ve.http_routes(server))
            self.assertTrue(all(r.ok for r in results), [(r.path, r.said) for r in results])
            # The probe file is gone afterwards.
            self.assertEqual(list((Path(root) / "w4ve/storage/media").iterdir()), [])

    def test_a_403_folder_is_caught(self):
        # The real 20-dic case: proxied routes fine, every folder 403, and
        # doctor said "0 problems".
        with tempfile.TemporaryDirectory() as root:
            base = self.serve(root, deny=True)
            server = fake_server(root, ROUTES, base)
            _base, results = fixes.check_routes(server, w4ve.http_routes(server))
            bad = [r for r in results if not r.ok]
            self.assertEqual([r.path for r in bad], ["/v1/media/"])
            self.assertEqual(bad[0].finding.code, "HTTP-ROUTE")
            self.assertIn("403", bad[0].finding.detail)

    def test_nothing_listening_is_one_finding(self):
        with tempfile.TemporaryDirectory() as root:
            server = fake_server(root, ROUTES, "http://127.0.0.1:9")
            _base, results = fixes.check_routes(server, w4ve.http_routes(server), timeout=2)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].finding.code, "HTTP-UNREACHABLE")


class AddressTests(unittest.TestCase):
    def test_sslip_names(self):
        self.assertEqual(fixes.sslip_name("203.0.113.7"), "203-0-113-7.sslip.io")
        self.assertTrue(fixes.sslip_name("2001:db8::1").endswith(".sslip.io"))

    def test_http_with_community_chat_needs_https(self):
        with tempfile.TemporaryDirectory() as root:
            server = fake_server(root, ROUTES, "http://chat.example.com")
            found = fixes.check_addresses(server, native_wanted=True)
            self.assertEqual([f.code for f in found], ["HTTPS-NEEDED"])
            self.assertIn("native_chat=no", found[0].fix)
            self.assertEqual(fixes.check_addresses(server, native_wanted=False), [])

    def test_a_private_ip_is_a_warning(self):
        with tempfile.TemporaryDirectory() as root:
            server = fake_server(root, ROUTES, "https://10.0.0.5")
            found = fixes.check_addresses(server, native_wanted=True)
            self.assertEqual([(f.code, f.level) for f in found], [("ADDRESS-PRIVATE", "warning")])


class CatalogDocsTests(unittest.TestCase):
    """Every code has its section, in both languages, at the anchor the link uses."""

    def anchors(self, path):
        text = path.read_text(encoding="utf-8")
        return {re.sub(r"[^a-z0-9 -]", "", m.group(1).strip().lower()).replace(" ", "-")
                for m in re.finditer(r"^## (.+)$", text, re.M)}

    def test_every_code_has_a_section(self):
        for page in ("docs/guide/fixes.md", "docs/guide/es/fixes.md"):
            anchors = self.anchors(HERE / page)
            for code in fixes.CATALOG:
                self.assertIn(code.lower(), anchors, f"{page} has no section for {code}")

    def test_findings_link_to_their_section(self):
        finding = fixes.Finding("HTTP-PERM", "x")
        self.assertTrue(finding.more.endswith("fixes.html#http-perm"))


if __name__ == "__main__":
    unittest.main()
