import json
import sys
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from auth import Auth  # noqa: E402
from render import safe_href  # noqa: E402
from scan import ScanError, save_scan  # noqa: E402
from server import Config, create_app  # noqa: E402
from store import Store  # noqa: E402

SCAN = {
    "generated_at": "2026-12-01 10:00:00 UTC",
    "system_info": {"hostname": "nas", "version": "27.0.0"},
    "warnings": ["Docker proxy: OSError: down"],
    "entries": [
        {"key": "truenas:scrutiny", "name": "Scrutiny", "state": "RUNNING", "source": "truenas",
         "hidden": False, "uis": [{"name": "Web UI", "url": "http://nas:30054/", "port": None}]},
        {"key": "docker:nas:mcp", "name": "MCP server", "state": "RUNNING", "source": "docker",
         "hidden": False, "uis": [{"name": "Web UI", "url": "http://nas:8811/", "port": 8811}]},
        {"key": "docker:nas:evil", "name": "<script>alert(1)</script>", "state": "RUNNING",
         "source": "docker", "hidden": False,
         "uis": [{"name": "x", "url": "javascript:alert(1)", "port": None},
                 {"name": "y", "url": "http://nas:9/", "port": 9}]},
    ],
}


class Harness(unittest.IsolatedAsyncioTestCase):
    async def make(self, view="", edit="", scan_func=None, with_cache=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        config = Config(scan_path=str(d / "scan.json"))
        if with_cache:
            save_scan(SCAN, config.scan_path)
        self.store = Store(str(d / "data.json"))
        self.config = config
        self.scan_calls = 0

        async def default_scan():
            self.scan_calls += 1
            return json.loads(json.dumps(SCAN))

        async def fake_check(entries):
            out = []
            for e in entries:
                e = dict(e)
                e["state"] = "UNREACHABLE" if "dead" in e["uis"][0]["url"] else "UP"
                out.append(e)
            return out

        app = create_app(config, Auth(view, edit), self.store,
                         scan_func=scan_func or default_scan, check_func=fake_check, background=False)
        self.app = app
        client = TestClient(TestServer(app), cookie_jar=aiohttp.CookieJar(unsafe=True))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client


class PageTests(Harness):
    async def test_empty_before_first_scan(self):
        c = await self.make()
        html = await (await c.get("/")).text()
        self.assertIn("No scan yet", html)
        self.assertIn("refresh-btn", html)

    async def test_cache_is_shown_at_startup_and_refresh_updates(self):
        c = await self.make(with_cache=True)
        html = await (await c.get("/")).text()
        self.assertIn("Scrutiny", html)
        self.assertIn("Docker proxy: OSError: down", html)  # warning shown
        self.assertEqual(self.scan_calls, 0)
        r = await c.post("/refresh")
        self.assertEqual((r.status, (await r.json())["status"]), (200, "ok"))
        self.assertEqual(self.scan_calls, 1)

    async def test_buttons_escaping_and_unsafe_links(self):
        c = await self.make(with_cache=True)
        html = await (await c.get("/")).text()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("javascript:alert", html)
        self.assertIn('href="http://nas:9/"', html)  # the safe button of that entry stays
        self.assertIn('href="http://nas:30054/"', html)

    def test_safe_href(self):
        self.assertEqual(safe_href(" http://a:1/ "), "http://a:1/")
        for bad in ("javascript:x", "data:text/html,x", "//a", "http://", "", None, "ftp://a/"):
            self.assertIsNone(safe_href(bad), bad)

    async def test_security_headers(self):
        c = await self.make()
        r = await c.get("/")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    async def test_refresh_failure_keeps_old_scan(self):
        async def failing():
            raise ScanError("both down")
        c = await self.make(with_cache=True, scan_func=failing)
        r = await c.post("/refresh")
        self.assertEqual(r.status, 502)
        self.assertIn("both down", (await r.json())["message"])
        self.assertIn("Scrutiny", await (await c.get("/")).text())

    async def test_unexpected_refresh_error_is_not_leaked(self):
        async def broken():
            raise RuntimeError("secret-token-123")
        c = await self.make(scan_func=broken)
        r = await c.post("/refresh")
        self.assertEqual(r.status, 500)
        self.assertNotIn("secret-token-123", await r.text())

    async def test_get_refresh_no_longer_exists(self):
        c = await self.make()
        self.assertEqual((await c.get("/refresh")).status, 405)


class HiddenAndEditApiTests(Harness):
    async def post(self, c, path, data):
        return await c.post(path, data=json.dumps(data), headers={"Content-Type": "application/json"})

    async def test_hide_rename_and_reset(self):
        c = await self.make(with_cache=True)
        r = await self.post(c, "/api/edit/entry", {"key": "docker:nas:mcp", "hidden": True, "name": "MCP"})
        self.assertEqual(r.status, 200)
        html = await (await c.get("/")).text()
        self.assertIn('class="card is-hidden" data-key="docker:nas:mcp"', html)  # editor still gets it
        self.assertIn('data-name="MCP"', html)
        await self.post(c, "/api/edit/entry", {"key": "docker:nas:mcp", "hidden": None, "name": None})
        html = await (await c.get("/")).text()
        self.assertIn('class="card" data-key="docker:nas:mcp"', html)
        self.assertIn("MCP server", html)

    async def test_bad_edit_requests(self):
        c = await self.make(with_cache=True)
        self.assertEqual((await self.post(c, "/api/edit/entry", {"key": "nope", "hidden": True})).status, 404)
        self.assertEqual((await self.post(c, "/api/edit/entry", {"key": "docker:nas:mcp", "hidden": "yes"})).status, 400)
        self.assertEqual((await self.post(c, "/api/edit/entry", {"key": "docker:nas:mcp", "name": 5})).status, 400)
        r = await c.post("/api/edit/entry", data="not json", headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 400)
        r = await c.post("/api/edit/entry", data="[1]", headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 400)

    async def test_manual_add_update_delete_with_liveness(self):
        c = await self.make()
        r = await self.post(c, "/api/edit/manual", {"name": "Router", "url": "http://192.168.1.1/", "note": "main"})
        self.assertEqual(r.status, 200)
        mid = (await r.json())["id"]
        html = await (await c.get("/")).text()
        self.assertIn("Router", html)
        self.assertIn('class="badge status-running">UP', html)
        self.assertIn(f'data-id="{mid}"', html)
        r = await self.post(c, f"/api/edit/manual/{mid}", {"url": "http://dead.example/"})
        self.assertEqual(r.status, 200)
        self.assertIn("UNREACHABLE", await (await c.get("/")).text())
        r = await c.delete(f"/api/edit/manual/{mid}")
        self.assertEqual(r.status, 200)
        self.assertNotIn("Router", await (await c.get("/")).text())
        self.assertEqual((await c.delete(f"/api/edit/manual/{mid}")).status, 404)
        self.assertEqual((await self.post(c, "/api/edit/manual/zzz", {"name": "x"})).status, 404)

    async def test_manual_validation_errors_are_400(self):
        c = await self.make()
        for bad in ({"name": "", "url": "http://a/"}, {"name": "a", "url": "ftp://a/"},
                    {"name": "a", "url": "http://a/", "check": "ping"}, {}):
            r = await self.post(c, "/api/edit/manual", bad)
            self.assertEqual(r.status, 400, bad)
            self.assertEqual((await r.json())["status"], "error")

    async def test_manual_entries_survive_refresh(self):
        c = await self.make()
        await self.post(c, "/api/edit/manual", {"name": "Router", "url": "http://192.168.1.1/"})
        await c.post("/refresh")
        self.assertIn("Router", await (await c.get("/")).text())
        self.assertIn("UP", await (await c.get("/")).text())


class AuthIntegrationTests(Harness):
    async def test_edit_locked_page_hides_hidden_entries_and_offers_login(self):
        c = await self.make(edit="boss", with_cache=True)
        self.store.set_hidden("docker:nas:mcp", True)
        html = await (await c.get("/")).text()
        self.assertNotIn("MCP server", html)  # not even in the page source
        self.assertIn("/login?role=edit", html)
        r = await c.post("/api/edit/entry", data=json.dumps({"key": "docker:nas:mcp", "hidden": False}),
                         headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 403)
        await c.post("/login", data={"role": "edit", "password": "boss"}, allow_redirects=False)
        html = await (await c.get("/")).text()
        self.assertIn("MCP server", html)
        self.assertIn("Sign out", html)
        self.assertNotIn("/login?role=edit", html)

    async def test_view_password_protects_page_and_refresh(self):
        c = await self.make(view="v", with_cache=True)
        self.assertEqual((await c.get("/", headers={"Accept": "text/html"}, allow_redirects=False)).status, 302)
        self.assertEqual((await c.post("/refresh")).status, 401)
        self.assertEqual(self.scan_calls, 0)
        await c.post("/login", data={"role": "view", "password": "v"}, allow_redirects=False)
        self.assertEqual((await c.post("/refresh")).status, 200)

    async def test_no_passwords_no_login_buttons(self):
        c = await self.make(with_cache=True)
        html = await (await c.get("/")).text()
        self.assertNotIn("Sign out", html)
        self.assertNotIn("role=edit", html)


if __name__ == "__main__":
    unittest.main()
