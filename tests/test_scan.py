import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import scan as scan_module  # noqa: E402
from scan import ScanError, load_scan, run_scan, save_scan  # noqa: E402
from store import Store  # noqa: E402
from view import build_view  # noqa: E402

APPS = [{"name": "Scrutiny", "id": "scrutiny", "state": "RUNNING",
         "portals": [{"name": "Web UI", "url": "http://nas:30054/"}]}]
INFO = {"hostname": "nas", "version": "27.0.0", "extra": "ignored"}


def container(name, project="", port=8080):
    return {"id": "abc", "name": name, "image": "i", "state": "running", "status": "Up",
            "labels": {}, "project": project, "service": "", "ports": [{"public": port, "private": port}]}


async def truenas_ok(url, key):
    return INFO, APPS


async def truenas_bad(url, key):
    raise ConnectionError("no route")


async def fetch_ok(url):
    return 200


def containers_func(items):
    async def load(proxy_url):
        return items
    return load


async def containers_bad(proxy_url):
    raise OSError("proxy down")


class ScanTests(unittest.IsolatedAsyncioTestCase):
    async def scan(self, **kw):
        args = dict(ws_url="wss://x", api_key="k", proxy_url="http://p:2375", host="nas",
                    load_truenas_func=truenas_ok,
                    load_containers_func=containers_func([container("dozzle")]), fetch=fetch_ok)
        args.update(kw)
        return await run_scan(**args)

    async def test_both_sources(self):
        result = await self.scan()
        keys = [e["key"] for e in result["entries"]]
        self.assertEqual(keys, ["truenas:scrutiny", "docker:nas:dozzle"])
        self.assertEqual(result["system_info"], {"hostname": "nas", "version": "27.0.0"})
        self.assertEqual(result["warnings"], [])

    async def test_truenas_containers_are_not_duplicated(self):
        result = await self.scan(load_containers_func=containers_func(
            [container("ix-scrutiny-scrutiny-1", project="ix-scrutiny", port=30054)]))
        self.assertEqual([e["key"] for e in result["entries"]], ["truenas:scrutiny"])

    async def test_truenas_down_docker_still_works_and_skips_ix_containers(self):
        result = await self.scan(load_truenas_func=truenas_bad, load_containers_func=containers_func(
            [container("ix-scrutiny-scrutiny-1", project="ix-scrutiny"), container("dozzle")]))
        self.assertEqual([e["key"] for e in result["entries"]], ["docker:nas:dozzle"])
        self.assertIn("TrueNAS API", result["warnings"][0])

    async def test_docker_down_truenas_still_works(self):
        result = await self.scan(load_containers_func=containers_bad)
        self.assertEqual([e["key"] for e in result["entries"]], ["truenas:scrutiny"])
        self.assertIn("Docker proxy", result["warnings"][0])

    async def test_both_down_raises(self):
        with self.assertRaises(ScanError):
            await self.scan(load_truenas_func=truenas_bad, load_containers_func=containers_bad)

    async def test_missing_settings_become_warnings(self):
        result = await self.scan(proxy_url="")
        self.assertIn("DOCKER_PROXY_URL", result["warnings"][0])
        result = await self.scan(host="")
        self.assertIn("DASHBOARD_HOST", result["warnings"][0])
        result = await self.scan(ws_url="")
        self.assertIn("TRUENAS_WS_URL", result["warnings"][0])
        with self.assertRaises(ScanError):
            await self.scan(ws_url="", proxy_url="")

    async def test_api_switched_off_uses_docker_only_without_warning(self):
        async def must_not_run(url, key):
            raise AssertionError("TrueNAS API must not be called")

        result = await self.scan(ws_url="", api_key="", load_truenas_func=must_not_run,
                                 load_containers_func=containers_func(
                                     [container("ix-scrutiny-scrutiny-1", project="ix-scrutiny", port=30054),
                                      container("dozzle")]))
        self.assertEqual(sorted(e["key"] for e in result["entries"]),
                         ["docker:nas:dozzle", "docker:nas:ix-scrutiny-scrutiny-1"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["system_info"], {"hostname": "", "version": ""})

    async def test_api_switched_off_and_docker_down_raises(self):
        with self.assertRaises(ScanError):
            await self.scan(ws_url="", api_key="", load_containers_func=containers_bad)

    async def test_half_configured_api_still_warns(self):
        result = await self.scan(api_key="")
        self.assertIn("TRUENAS_WS_URL", result["warnings"][0])


class CacheAndViewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    async def test_save_and_load_roundtrip(self):
        path = str(self.dir / "sub" / "scan.json")
        self.assertIsNone(load_scan(path))
        scan = await run_scan("wss://x", "k", "", "nas", load_truenas_func=truenas_ok)
        save_scan(scan, path)
        self.assertEqual(load_scan(path)["entries"], scan["entries"])
        self.assertEqual(os.listdir(self.dir / "sub"), ["scan.json"])  # no temp files left

    def test_unreadable_cache_is_none(self):
        path = self.dir / "scan.json"
        path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(load_scan(str(path)))
        path.write_text('{"entries": 5}', encoding="utf-8")
        self.assertIsNone(load_scan(str(path)))

    def test_scan_path_next_to_store(self):
        with mock.patch.dict(os.environ, {"DASHBOARD_DATA_PATH": "/x/y/data.json"}):
            os.environ.pop("DASHBOARD_SCAN_PATH", None)
            self.assertEqual(scan_module.resolve_scan_path(), "/x/y/dashboard_scan.json")

    async def test_view_merges_scan_manual_and_overrides(self):
        store = Store(str(self.dir / "data.json"))
        manual = store.add_manual("Router", "http://192.168.1.1/")
        store.set_name("truenas:scrutiny", "Disks")
        store.set_hidden("manual:" + manual["id"], True)
        scan = await run_scan("wss://x", "k", "", "nas", load_truenas_func=truenas_ok)
        view = build_view(scan, store, {"manual:" + manual["id"]: "UP"})
        self.assertEqual([e["name"] for e in view], ["Disks", "Router"])
        self.assertEqual(view[0]["original_name"], "Scrutiny")
        self.assertEqual((view[1]["state"], view[1]["hidden"]), (("UP"), True))
        self.assertEqual(build_view(None, store)[0]["state"], "UNKNOWN")
        self.assertEqual(scan["entries"][0]["name"], "Scrutiny")  # cached scan is not modified


if __name__ == "__main__":
    unittest.main()
