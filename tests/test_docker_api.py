import os
import sys
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import docker_api  # noqa: E402
from docker_api import DockerAPIError, list_containers, resolve_proxy_url  # noqa: E402

SAMPLE = [
    {
        "Id": "abcdef1234567890",
        "Names": ["/scrutiny"],
        "Image": "ghcr.io/analogj/scrutiny:latest",
        "State": "running",
        "Status": "Up 2 days",
        "Labels": {
            "com.docker.compose.project": "monitoring",
            "com.docker.compose.service": "scrutiny",
            "dashboard.name": "Scrutiny",
        },
        "Ports": [
            {"IP": "0.0.0.0", "PrivatePort": 8080, "PublicPort": 8085, "Type": "tcp"},
            {"IP": "::", "PrivatePort": 8080, "PublicPort": 8085, "Type": "tcp"},
            {"IP": "0.0.0.0", "PrivatePort": 8086, "PublicPort": 8086, "Type": "tcp"},
            {"IP": "0.0.0.0", "PrivatePort": 53, "PublicPort": 5353, "Type": "udp"},
            {"PrivatePort": 9999, "Type": "tcp"},
        ],
    },
    {"Id": "1111", "Names": ["/helper"], "Image": "alpine", "State": "running"},
    "not a dict",
]


def make_app(payload=None, status=200, seen=None):
    async def containers(request):
        if seen is not None:
            seen.append((request.method, request.path_qs))
        return web.json_response(SAMPLE if payload is None else payload, status=status)

    app = web.Application()
    app.router.add_route("*", "/containers/json", containers)
    return app


class DockerApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_normalizes_containers_and_ports(self):
        server = TestServer(make_app())
        await server.start_server()
        try:
            result = await list_containers(str(server.make_url("")))
        finally:
            await server.close()

        self.assertEqual(len(result), 2)
        scrutiny = result[0]
        self.assertEqual(scrutiny["id"], "abcdef123456")
        self.assertEqual(scrutiny["name"], "scrutiny")
        self.assertEqual(scrutiny["state"], "running")
        self.assertEqual(scrutiny["project"], "monitoring")
        self.assertEqual(scrutiny["service"], "scrutiny")
        self.assertEqual(scrutiny["labels"]["dashboard.name"], "Scrutiny")
        self.assertEqual(
            [p["public"] for p in scrutiny["ports"]], [8085, 8086]
        )  # IPv6 duplicate, UDP and unpublished ports removed
        self.assertEqual(result[1]["ports"], [])

    async def test_only_a_get_on_the_container_list_is_sent(self):
        seen = []
        server = TestServer(make_app(seen=seen))
        await server.start_server()
        try:
            await list_containers(str(server.make_url("")))
        finally:
            await server.close()

        self.assertEqual(seen, [("GET", "/containers/json")])

    async def test_non_200_is_an_error(self):
        server = TestServer(make_app(payload={"message": "denied"}, status=403))
        await server.start_server()
        try:
            with self.assertRaises(DockerAPIError) as ctx:
                await list_containers(str(server.make_url("")))
        finally:
            await server.close()

        self.assertIn("403", str(ctx.exception))
        self.assertNotIn("denied", str(ctx.exception))

    async def test_non_list_is_an_error(self):
        server = TestServer(make_app(payload={"a": 1}))
        await server.start_server()
        try:
            with self.assertRaises(DockerAPIError):
                await list_containers(str(server.make_url("")))
        finally:
            await server.close()

    async def test_unreachable_proxy_is_an_error(self):
        with self.assertRaises(DockerAPIError):
            await list_containers("http://127.0.0.1:1", timeout=1)

    async def test_missing_or_bad_url(self):
        os.environ.pop("DOCKER_PROXY_URL", None)
        with self.assertRaises(DockerAPIError):
            await list_containers()
        for bad in ("ftp://host", "unix://host/var/run/docker.sock", "http://", "host:2375"):
            with self.assertRaises(DockerAPIError):
                resolve_proxy_url(bad)

    async def test_url_from_environment(self):
        os.environ["DOCKER_PROXY_URL"] = "http://proxy:2375/"
        try:
            self.assertEqual(resolve_proxy_url(), "http://proxy:2375")
        finally:
            os.environ.pop("DOCKER_PROXY_URL", None)


if __name__ == "__main__":
    unittest.main()
