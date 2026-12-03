import asyncio
import sys
import time
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from liveness import (  # noqa: E402
    STATE_DOWN,
    STATE_UP,
    check_entry,
    check_manual_entries,
    host_and_port,
)


def status_app(status, delay=0):
    async def handler(request):
        if delay:
            await asyncio.sleep(delay)
        return web.Response(status=status, text="x")

    app = web.Application()
    app.router.add_get("/{tail:.*}", handler)
    return app


def manual(entry_id, url, check="http"):
    return {
        "key": f"manual:{entry_id}", "name": entry_id, "state": "UNKNOWN",
        "source": "manual", "hidden": False, "check": check,
        "uis": [{"name": "Web UI", "url": url, "port": None}],
    }


async def silent_server():
    """Accepts TCP connections and never answers (like a hung service)."""
    async def handler(reader, writer):
        await asyncio.sleep(30)

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def junk_server():
    """Accepts TCP and speaks something that is not HTTP."""
    async def handler(reader, writer):
        writer.write(b"\x00\x01 not http\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


class CheckEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_status_rules(self):
        expected = {200: STATE_UP, 401: STATE_UP, 404: STATE_UP, 503: STATE_DOWN, 502: STATE_DOWN}
        for status, state in expected.items():
            server = TestServer(status_app(status))
            await server.start_server()
            try:
                self.assertEqual(await check_entry(str(server.make_url("/")), "http"), state, status)
            finally:
                await server.close()

    async def test_closed_port_is_down_for_both_check_types(self):
        for check in ("http", "port"):
            self.assertEqual(await check_entry("http://127.0.0.1:1/", check), STATE_DOWN)

    async def test_port_check_is_up_for_any_listening_service(self):
        server, port = await junk_server()
        try:
            url = f"http://127.0.0.1:{port}/"
            self.assertEqual(await check_entry(url, "port"), STATE_UP)
            self.assertEqual(await check_entry(url, "http", timeout=1), STATE_DOWN)  # not HTTP
        finally:
            server.close()
            await server.wait_closed()

    async def test_slow_service_is_down_within_the_timeout(self):
        server = TestServer(status_app(200, delay=5))
        await server.start_server()
        started = time.monotonic()
        try:
            state = await check_entry(str(server.make_url("/")), "http", timeout=0.5)
        finally:
            await server.close()
        self.assertEqual(state, STATE_DOWN)
        self.assertLess(time.monotonic() - started, 2)

    async def test_exception_in_a_check_is_down_not_raised(self):
        async def boom(url):
            raise RuntimeError("x")

        self.assertEqual(await check_entry("http://a/", "http", fetch=boom), STATE_DOWN)

    def test_default_ports(self):
        self.assertEqual(host_and_port("https://h/x"), ("h", 443))
        self.assertEqual(host_and_port("http://h/"), ("h", 80))
        self.assertEqual(host_and_port("http://h:5000/"), ("h", 5000))


class CheckManualEntriesTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_hung_entry_does_not_delay_the_others(self):
        good = TestServer(status_app(200))
        await good.start_server()
        hung, hung_port = await silent_server()
        entries = [manual("hung", f"http://127.0.0.1:{hung_port}/")]
        entries += [manual(f"ok{i}", str(good.make_url("/"))) for i in range(5)]
        started = time.monotonic()
        try:
            result = await check_manual_entries(entries, timeout=1)
        finally:
            await good.close()
            hung.close()
        elapsed = time.monotonic() - started
        states = {e["name"]: e["state"] for e in result}
        self.assertEqual(states["hung"], STATE_DOWN)
        self.assertTrue(all(states[f"ok{i}"] == STATE_UP for i in range(5)))
        self.assertLess(elapsed, 2.5)  # parallel: about 1 s, not 1 s per entry

    async def test_input_unchanged_order_kept_and_other_sources_untouched(self):
        auto = {"key": "docker:nas:a", "name": "a", "state": "RUNNING", "source": "docker",
                "hidden": False, "uis": [{"name": "Web UI", "url": "http://127.0.0.1:1/", "port": 1}]}
        entries = [manual("m1", "http://127.0.0.1:1/"), auto, manual("m2", "http://127.0.0.1:1/", "port")]
        result = await check_manual_entries(entries, timeout=1)
        self.assertEqual([e["key"] for e in result], ["manual:m1", "docker:nas:a", "manual:m2"])
        self.assertEqual(result[1]["state"], "RUNNING")  # automatic entry not checked here
        self.assertEqual(result[0]["state"], STATE_DOWN)
        self.assertEqual(entries[0]["state"], "UNKNOWN")  # input not modified

    async def test_empty_list(self):
        self.assertEqual(await check_manual_entries([]), [])


if __name__ == "__main__":
    unittest.main()
