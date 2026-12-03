import asyncio
import sys
import time
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from web_detect import fetch_status, probe_port, resolve_container_uis  # noqa: E402


def status_app(status, seen=None, headers=None, delay=0):
    async def handler(request):
        if seen is not None:
            seen.append(request.path)
        if delay:
            await asyncio.sleep(delay)
        return web.Response(status=status, text="x", headers=headers or {})

    app = web.Application()
    app.router.add_get("/{tail:.*}", handler)
    return app


def container(ports, labels=None, name="svc"):
    return {
        "name": name,
        "labels": labels or {},
        "ports": [{"public": p, "private": p} for p in ports],
    }


def fake_fetch(table, calls=None):
    """table maps url -> status (None = no answer). Unknown urls = no answer."""

    async def fetch(url):
        if calls is not None:
            calls.append(url)
        value = table.get(url)
        if isinstance(value, Exception):
            raise value
        return value

    return fetch


class FetchStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_any_http_status_counts(self):
        for status in (200, 401, 403, 404, 500):
            server = TestServer(status_app(status))
            await server.start_server()
            try:
                self.assertEqual(await fetch_status(str(server.make_url("/"))), status)
            finally:
                await server.close()

    async def test_redirect_is_not_followed(self):
        seen = []
        server = TestServer(status_app(302, seen, {"Location": "/other"}))
        await server.start_server()
        try:
            self.assertEqual(await fetch_status(str(server.make_url("/"))), 302)
        finally:
            await server.close()
        self.assertEqual(seen, ["/"])

    async def test_closed_port_gives_none(self):
        self.assertIsNone(await fetch_status("http://127.0.0.1:1/"))

    async def test_non_http_service_gives_none(self):
        async def junk(reader, writer):
            writer.write(b"\x00\x01 this is not http\r\n\r\n")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(junk, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            self.assertIsNone(await fetch_status(f"http://127.0.0.1:{port}/", timeout=1))
        finally:
            server.close()
            await server.wait_closed()

    async def test_slow_service_times_out(self):
        server = TestServer(status_app(200, delay=3))
        await server.start_server()
        started = time.monotonic()
        try:
            self.assertIsNone(await fetch_status(str(server.make_url("/")), timeout=0.5))
        finally:
            await server.close()
        self.assertLess(time.monotonic() - started, 2.5)


class ProbePortTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_answer_is_http(self):
        fetch = fake_fetch({"http://h:80/": 401})
        self.assertEqual(await probe_port("h", 80, fetch), "http")

    async def test_http_400_then_https_answer_is_https(self):
        fetch = fake_fetch({"http://h:443/": 400, "https://h:443/": 200})
        self.assertEqual(await probe_port("h", 443, fetch), "https")

    async def test_http_400_and_no_https_stays_http(self):
        fetch = fake_fetch({"http://h:81/": 400})
        self.assertEqual(await probe_port("h", 81, fetch), "http")

    async def test_only_https_answers(self):
        fetch = fake_fetch({"https://h:8443/": 200})
        self.assertEqual(await probe_port("h", 8443, fetch), "https")

    async def test_nothing_answers(self):
        self.assertIsNone(await probe_port("h", 5432, fake_fetch({})))

    async def test_exception_in_probe_means_no_web_ui(self):
        fetch = fake_fetch({"http://h:1/": RuntimeError("boom")})
        self.assertIsNone(await probe_port("h", 1, fetch))


class ResolveContainerTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_web_port_is_named_web_ui(self):
        fetch = fake_fetch({"http://nas:8085/": 200})
        result = await resolve_container_uis(container([8085, 5432]), "nas", fetch)
        self.assertFalse(result["hidden"])
        self.assertEqual(
            result["uis"], [{"name": "Web UI", "url": "http://nas:8085/", "port": 8085}]
        )

    async def test_several_web_ports_are_named_by_port_or_label(self):
        fetch = fake_fetch({"http://nas:8085/": 200, "http://nas:8086/": 404})
        labels = {"dashboard.port.8086": "InfluxDB"}
        result = await resolve_container_uis(container([8085, 8086], labels), "nas", fetch)
        self.assertEqual([u["name"] for u in result["uis"]], ["8085", "InfluxDB"])

    async def test_hide_label_skips_probing(self):
        calls = []
        result = await resolve_container_uis(
            container([8085], {"dashboard.hide": "true"}), "nas", fake_fetch({}, calls)
        )
        self.assertTrue(result["hidden"])
        self.assertEqual(result["uis"], [])
        self.assertEqual(calls, [])

    async def test_url_label_overrides_detection(self):
        calls = []
        labels = {"dashboard.url": "https://app.example.lan/", "dashboard.name": "My App"}
        result = await resolve_container_uis(container([8085], labels), "nas", fake_fetch({}, calls))
        self.assertEqual(result["name"], "My App")
        self.assertEqual(result["uis"][0]["url"], "https://app.example.lan/")
        self.assertEqual(calls, [])

    async def test_invalid_url_label_is_ignored(self):
        fetch = fake_fetch({"http://nas:8085/": 200})
        labels = {"dashboard.url": "javascript:alert(1)"}
        result = await resolve_container_uis(container([8085], labels), "nas", fetch)
        self.assertEqual(result["uis"][0]["url"], "http://nas:8085/")

    async def test_no_ports_or_no_web_means_nothing_to_show(self):
        self.assertEqual((await resolve_container_uis(container([]), "nas", fake_fetch({})))["uis"], [])
        self.assertEqual(
            (await resolve_container_uis(container([5432]), "nas", fake_fetch({})))["uis"], []
        )

    async def test_one_failing_probe_does_not_break_the_others(self):
        fetch = fake_fetch({"http://nas:1/": RuntimeError("x"), "http://nas:2/": 200})
        result = await resolve_container_uis(container([1, 2]), "nas", fetch)
        self.assertEqual([u["port"] for u in result["uis"]], [2])

    async def test_long_names_are_cut(self):
        labels = {"dashboard.name": "n" * 200}
        result = await resolve_container_uis(container([], labels), "nas", fake_fetch({}))
        self.assertEqual(len(result["name"]), 60)


if __name__ == "__main__":
    unittest.main()
