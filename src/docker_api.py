import logging
import os
from typing import Any
from urllib.parse import urlparse

import aiohttp

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 5


class DockerAPIError(Exception):
    """Raised when the Docker proxy cannot be read."""


def resolve_proxy_url(url: str | None = None) -> str:
    """Return a validated proxy base URL (argument first, then DOCKER_PROXY_URL)."""
    value = (url if url is not None else os.getenv("DOCKER_PROXY_URL", "")).strip()
    value = value.rstrip("/")

    if not value:
        raise DockerAPIError("DOCKER_PROXY_URL is not set")

    parsed = urlparse(value)
    if parsed.scheme == "unix":
        # Direct, read-only use of the Docker socket, for example unix:///var/run/docker.sock
        if not parsed.path or parsed.netloc:
            raise DockerAPIError("a unix: address must look like unix:///var/run/docker.sock")
        return value
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise DockerAPIError("DOCKER_PROXY_URL must be an http://, https:// or unix:/// address")

    return value


def _normalize_ports(ports: Any) -> list[dict]:
    """Keep published TCP ports only, one entry per public port (IPv4/IPv6 merged)."""
    result: list[dict] = []
    seen: set[int] = set()

    if not isinstance(ports, list):
        return result

    for item in ports:
        if not isinstance(item, dict):
            continue

        public = item.get("PublicPort")
        private = item.get("PrivatePort")
        proto = str(item.get("Type") or "tcp").lower()

        if proto != "tcp":
            continue
        if not isinstance(public, int) or isinstance(public, bool):
            continue
        if public in seen:
            continue

        seen.add(public)
        result.append(
            {
                "public": public,
                "private": private
                if isinstance(private, int) and not isinstance(private, bool)
                else None,
            }
        )

    result.sort(key=lambda port: port["public"])
    return result


def _normalize_container(container: dict) -> dict:
    names = container.get("Names")
    name = ""
    if isinstance(names, list) and names and isinstance(names[0], str):
        name = names[0].lstrip("/")

    raw_labels = container.get("Labels")
    labels: dict[str, str] = {}
    if isinstance(raw_labels, dict):
        labels = {
            str(key): str(value)
            for key, value in raw_labels.items()
            if isinstance(key, str)
        }

    container_id = str(container.get("Id") or "")

    return {
        "id": container_id[:12],
        "name": name or container_id[:12] or "unknown",
        "image": str(container.get("Image") or ""),
        "state": str(container.get("State") or "unknown").lower(),
        "status": str(container.get("Status") or ""),
        "labels": labels,
        "project": labels.get("com.docker.compose.project", ""),
        "service": labels.get("com.docker.compose.service", ""),
        "ports": _normalize_ports(container.get("Ports")),
    }


async def list_containers(
    proxy_url: str | None = None,
    session: aiohttp.ClientSession | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> list[dict]:
    """Read the running containers through the read-only Docker proxy (or the Docker socket itself: unix:///...).

    Only a GET on /containers/json is sent. Nothing else is ever requested.
    """
    base = resolve_proxy_url(proxy_url)
    client_timeout = aiohttp.ClientTimeout(total=timeout)

    owns_session = session is None
    if base.startswith("unix:"):
        url = "http://docker/containers/json"
        if owns_session:
            session = aiohttp.ClientSession(
                timeout=client_timeout, connector=aiohttp.UnixConnector(path=urlparse(base).path)
            )
    else:
        url = f"{base}/containers/json"
        if owns_session:
            session = aiohttp.ClientSession(timeout=client_timeout)

    try:
        async with session.get(url, timeout=client_timeout) as response:
            if response.status != 200:
                raise DockerAPIError(
                    f"Docker proxy answered HTTP {response.status} for the container list"
                )
            data = await response.json(content_type=None)
    except DockerAPIError:
        raise
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        logger.warning("Docker proxy read failed: %s", exc)
        raise DockerAPIError(f"Cannot read Docker proxy: {type(exc).__name__}") from exc
    finally:
        if owns_session:
            await session.close()

    if not isinstance(data, list):
        raise DockerAPIError("Docker proxy container list must be a list")

    return [_normalize_container(item) for item in data if isinstance(item, dict)]
