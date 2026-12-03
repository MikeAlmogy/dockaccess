import sys
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agent import create_agent_app
from scan import ScanError
from server import Config

SCAN = {"generated_at": "t0", "system_info": {"hostname": "h"}, "entries": [{"key": "docker:n:web", "name": "web"}], "warnings": []}


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def client(self, token="", scan_func=None):
        self.calls = 0

        async def default_scan():
            self.calls += 1
            return dict(SCAN)

        config = Config(scan_path="")
        app = create_agent_app(config, token, scan_func or default_scan, background=False)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def test_unwritable_cache_folder_does_not_break_the_agent(self):
        import tempfile
        with tempfile.NamedTemporaryFile() as blocker:
            async def scan():
                return dict(SCAN)
            app = create_agent_app(Config(scan_path=blocker.name + "/scan.json"), "", scan, background=False)
            client = TestClient(TestServer(app))
            await client.start_server()
            self.addAsyncCleanup(client.close)
            r = await client.get("/api/entries")
            self.assertEqual(r.status, 200)
            self.assertEqual((await r.json())["entries"][0]["key"], "docker:n:web")

    async def test_answer_has_only_generated_at_and_entries(self):
        c = await self.client()
        data = await (await c.get("/api/entries")).json()
        self.assertEqual(sorted(data), ["entries", "generated_at"])

    async def test_health_is_open(self):
        c = await self.client(token="x")
        self.assertEqual((await c.get("/health")).status, 200)

    async def test_first_request_scans_then_uses_cache(self):
        c = await self.client()
        r = await c.get("/api/entries")
        self.assertEqual((await r.json())["entries"][0]["key"], "docker:n:web")
        await c.get("/api/entries")
        self.assertEqual(self.calls, 1)

    async def test_refresh_is_rate_limited(self):
        c = await self.client()
        await c.get("/api/entries?refresh=1")
        await c.get("/api/entries?refresh=1")
        self.assertEqual(self.calls, 1)

    async def test_token(self):
        c = await self.client(token="sek")
        self.assertEqual((await c.get("/api/entries")).status, 401)
        self.assertEqual((await c.get("/api/entries", headers={"Authorization": "Bearer nope"})).status, 401)
        self.assertEqual((await c.get("/api/entries", headers={"Authorization": "Bearer sek"})).status, 200)
        self.assertEqual(self.calls, 1)

    async def test_scan_failure(self):
        async def broken():
            raise ScanError("docker down")
        c = await self.client(scan_func=broken)
        r = await c.get("/api/entries")
        self.assertEqual(r.status, 502)
        self.assertNotIn("docker down", await r.text())

    async def test_failed_refresh_keeps_last_scan(self):
        state = {"n": 0}
        async def flaky():
            state["n"] += 1
            if state["n"] > 1:
                raise ScanError("down")
            return dict(SCAN)
        c = await self.client(scan_func=flaky)
        await c.get("/api/entries")
        self.assertEqual(state["n"], 1)
        c.server.app["data"]["scanned_at"] = -1e9
        r = await c.get("/api/entries?refresh=1")
        self.assertEqual(r.status, 200)
        self.assertEqual(state["n"], 2)


if __name__ == "__main__":
    unittest.main()