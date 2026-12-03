import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from auth import Auth  # noqa: E402
from scan import ScanError  # noqa: E402
from server import Config, create_app, refresh_all  # noqa: E402
from sources import collect_remote  # noqa: E402
from store import Store  # noqa: E402


def local_scan():
    return {"generated_at": "t1", "system_info": {"hostname": "nas"}, "warnings": [],
            "entries": [{"key": "docker:nas:web", "name": "Web", "state": "RUNNING", "source": "docker",
                         "hidden": False, "uis": [{"name": "Web UI", "url": "http://nas:80/", "port": 80}]}]}


def remote_payload(name="Remote app"):
    return {"generated_at": "t2", "entries": [{"key": "docker:dgx:r", "name": name, "state": "RUNNING",
                                               "source": "docker", "hidden": False,
                                               "uis": [{"name": "Web UI", "url": "http://dgx:5001/", "port": 5001}]}]}


class ServerPlumbing(unittest.IsolatedAsyncioTestCase):
    async def make(self, proxy="http://proxy:2375", fail_local=False, remote_up=True, edit=""):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.config = Config(scan_path=str(d / "scan.json"), proxy_url=proxy, host_id="nas", server_name="Home")
        self.store = Store(str(d / "data.json"))
        self.state = {"fail_local": fail_local, "remote_up": remote_up}

        async def scan():
            if self.state["fail_local"]:
                raise ScanError("docker down")
            return local_scan()

        async def fetch(url, token, timeout):
            if not self.state["remote_up"]:
                raise OSError("down")
            return remote_payload()

        async def remote(servers, previous):
            return await collect_remote(servers, previous, fetch=fetch, environ={})

        async def check(entries):
            return [dict(e, state="UP") for e in entries]

        app = create_app(self.config, Auth("", edit), self.store, scan_func=scan, check_func=check,
                         background=False, remote_func=remote)
        self.app = app
        client = TestClient(TestServer(app), cookie_jar=aiohttp.CookieJar(unsafe=True))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    def keys(self):
        return [e["key"] for e in self.app["data"]["scan"]["entries"]]

    async def test_add_server_refreshes_and_merges(self):
        c = await self.make()
        r = await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})
        self.assertEqual((await r.json())["id"], "dgx")
        self.assertEqual(self.keys(), ["docker:nas:web", "srv:dgx:docker:dgx:r"])
        scan = self.app["data"]["scan"]
        self.assertEqual([e["server_name"] for e in scan["entries"]], ["Home", "DGX"])
        self.assertEqual(scan["servers"][0]["ok"], True)
        html = await (await c.get("/")).text()
        self.assertIn("Remote app", html)

    async def test_unreachable_server_keeps_old_entries_stale(self):
        c = await self.make()
        await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})
        self.state["remote_up"] = False
        r = await c.post("/refresh")
        self.assertEqual(r.status, 200)
        remote = [e for e in self.app["data"]["scan"]["entries"] if e["key"].startswith("srv:")]
        self.assertEqual([e["stale"] for e in remote], [True])
        self.assertTrue(any("DGX" in w and "last known" in w for w in self.app["data"]["scan"]["warnings"]))

    async def test_local_failure_with_servers_keeps_going(self):
        c = await self.make()
        await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})
        self.state["fail_local"] = True
        r = await c.post("/refresh")
        self.assertEqual(r.status, 200)
        entries = {e["key"]: e for e in self.app["data"]["scan"]["entries"]}
        self.assertTrue(entries["docker:nas:web"]["stale"])
        self.assertFalse(entries["srv:dgx:docker:dgx:r"]["stale"])

    async def test_local_failure_without_servers_still_fails(self):
        c = await self.make(fail_local=True)
        self.assertEqual((await c.post("/refresh")).status, 502)

    async def test_no_local_source_shows_only_remote(self):
        c = await self.make(proxy="")
        await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})
        self.assertEqual(self.keys(), ["srv:dgx:docker:dgx:r"])

    async def test_update_delete_and_validation(self):
        c = await self.make()
        await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})
        self.assertEqual((await c.post("/api/edit/server", json={"name": "", "url": "http://x"})).status, 400)
        self.assertEqual((await c.post("/api/edit/server/nope", json={"name": "x"})).status, 404)
        self.assertEqual((await c.post("/api/edit/server/dgx", json={"name": "GPU box"})).status, 200)
        self.assertEqual(self.store.list_servers()[0]["name"], "GPU box")
        self.assertEqual((await c.delete("/api/edit/server/dgx")).status, 200)
        self.assertEqual(self.keys(), ["docker:nas:web"])
        self.assertEqual((await c.delete("/api/edit/server/dgx")).status, 404)

    async def test_hide_and_rename_work_on_remote_entries_and_die_with_the_server(self):
        c = await self.make()
        await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})
        key = "srv:dgx:docker:dgx:r"
        r = await c.post("/api/edit/entry", json={"key": key, "hidden": True})
        self.assertEqual(r.status, 200)
        self.assertIn(key, self.store.overrides())
        await c.delete("/api/edit/server/dgx")
        self.assertEqual(self.store.overrides(), {})

    async def test_unwritable_cache_does_not_break_refresh(self):
        c = await self.make()
        self.config.scan_path = "/proc/nope/scan.json"
        self.assertEqual((await c.post("/refresh")).status, 200)
        self.assertEqual(self.keys(), ["docker:nas:web"])

    async def test_server_deleted_during_refresh_does_not_come_back(self):
        c = await self.make()
        await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})
        await self.app["refresh_lock"].acquire()
        try:
            self.assertEqual((await c.delete("/api/edit/server/dgx")).status, 200)
        finally:
            self.app["refresh_lock"].release()
        html = await (await c.get("/")).text()
        self.assertNotIn("Remote app", html)
        await refresh_all(self.app)
        self.assertEqual(self.keys(), ["docker:nas:web"])

    async def test_server_added_during_refresh_is_read_afterwards(self):
        c = await self.make()
        await self.app["refresh_lock"].acquire()
        try:
            self.assertEqual((await c.post("/api/edit/server", json={"name": "DGX", "url": "http://dgx:8890"})).status, 200)
        finally:
            self.app["refresh_lock"].release()
        self.assertTrue(self.app["data"].get("dirty"))
        await refresh_all(self.app)
        self.assertIn("srv:dgx:docker:dgx:r", self.keys())

    async def test_old_cache_entries_get_a_server_label_when_local_fails(self):
        c = await self.make(fail_local=True)
        self.app["data"]["scan"] = {"generated_at": "old", "entries": local_scan()["entries"], "warnings": []}
        self.store.add_server("DGX", "http://dgx:8890")
        await refresh_all(self.app)
        local = [e for e in self.app["data"]["scan"]["entries"] if not e["key"].startswith("srv:")][0]
        self.assertEqual((local["server"], local["server_name"], local["stale"]), ("nas", "Home", True))

    async def test_server_endpoints_need_edit_rights(self):
        c = await self.make(edit="secret")
        r = await c.post("/api/edit/server", json={"name": "A", "url": "http://a"})
        self.assertIn(r.status, (401, 403))


if __name__ == "__main__":
    unittest.main()