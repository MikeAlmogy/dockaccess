import asyncio
import sys
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sources import RemoteError, clean_entries, collect_remote, fetch_json, is_placeholder  # noqa: E402


class FetchJsonTests(unittest.IsolatedAsyncioTestCase):
    async def serve(self, handler):
        app = web.Application()
        app.router.add_get("/api/entries", handler)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        return f"http://127.0.0.1:{server.port}/api/entries"

    async def test_large_answer_is_read_completely(self):
        big = {"entries": [{"key": f"k{i}", "name": "n" * 100} for i in range(5000)]}

        async def handler(request):
            return web.json_response(big)
        url = await self.serve(handler)
        got = await fetch_json(url, "", 5)
        self.assertEqual(len(got["entries"]), 5000)

    async def test_status_redirect_and_size(self):
        async def deny(request):
            return web.Response(status=401)
        with self.assertRaises(RemoteError):
            await fetch_json(await self.serve(deny), "", 5)

        async def redirect(request):
            raise web.HTTPFound("http://127.0.0.1:1/")
        with self.assertRaises(RemoteError):
            await fetch_json(await self.serve(redirect), "", 5)

        async def huge(request):
            return web.Response(body=b"[" + b"1," * (3 * 1024 * 1024) + b"1]", content_type="application/json")
        with self.assertRaises(RemoteError):
            await fetch_json(await self.serve(huge), "", 5)

    async def test_token_is_sent(self):
        seen = {}

        async def handler(request):
            seen["auth"] = request.headers.get("Authorization")
            return web.json_response({"entries": []})
        await fetch_json(await self.serve(handler), "abc", 5)
        self.assertEqual(seen["auth"], "Bearer abc")


class PlaceholderAndKeys(unittest.IsolatedAsyncioTestCase):
    def test_placeholder(self):
        self.assertTrue(is_placeholder("<WRITE TOKEN HERE>"))
        self.assertTrue(is_placeholder(" <write token here> "))
        self.assertFalse(is_placeholder(""))
        self.assertFalse(is_placeholder("abc123"))

    async def test_placeholder_token_is_refused_and_nothing_is_fetched(self):
        called = []

        async def fetch(url, token, timeout):
            called.append(url)
            return {"entries": []}
        _, status = await collect_remote([{"id": "a", "name": "A", "url": "http://a"}], fetch=fetch,
                                         environ={"AGENT_TOKEN_A": "<WRITE TOKEN HERE>"})
        self.assertEqual(called, [])
        self.assertFalse(status[0]["ok"])
        self.assertIn("AGENT_TOKEN_A", status[0]["error"])

    def test_long_remote_keys_are_cut_to_150(self):
        out = clean_entries([{"key": "k" * 400, "name": "n"}])
        self.assertEqual(len(out[0]["key"]), 150)


if __name__ == "__main__":
    unittest.main()