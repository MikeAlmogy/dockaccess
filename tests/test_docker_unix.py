import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from docker_api import DockerAPIError, list_containers, resolve_proxy_url  # noqa: E402


class UnixSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_containers_over_a_unix_socket(self):
        seen = []

        async def containers(request):
            seen.append((request.method, request.path))
            return web.json_response([{"Id": "abcdef1234567890", "Names": ["/web"], "Image": "i",
                                       "State": "running", "Status": "Up", "Labels": {},
                                       "Ports": [{"PublicPort": 8080, "PrivatePort": 80, "Type": "tcp"}]}])

        app = web.Application()
        app.router.add_get("/containers/json", containers)
        runner = web.AppRunner(app)
        await runner.setup()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "docker.sock")
            site = web.UnixSite(runner, path)
            await site.start()
            try:
                result = await list_containers("unix://" + path)
            finally:
                await runner.cleanup()
        self.assertEqual(seen, [("GET", "/containers/json")])
        self.assertEqual(result[0]["name"], "web")
        self.assertEqual(result[0]["ports"], [{"public": 8080, "private": 80}])

    def test_unix_address_is_validated(self):
        self.assertEqual(resolve_proxy_url("unix:///var/run/docker.sock"), "unix:///var/run/docker.sock")
        with self.assertRaises(DockerAPIError):
            resolve_proxy_url("unix://host/var/run/docker.sock")
        with self.assertRaises(DockerAPIError):
            resolve_proxy_url("ftp://x")


if __name__ == "__main__":
    unittest.main()