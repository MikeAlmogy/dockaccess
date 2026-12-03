import asyncio
import logging
from typing import Awaitable, Callable
from urllib.parse import urlparse

import aiohttp

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_SECONDS = 2
MAX_PARALLEL_PROBES = 20
MAX_NAME_LENGTH = 60

LABEL_NAME = "dashboard.name"
LABEL_URL = "dashboard.url"
LABEL_HIDE = "dashboard.hide"
LABEL_PORT_PREFIX = "dashboard.port."

FetchFunc = Callable[[str], Awaitable[int | None]]


async def fetch_status(url: str, timeout: float = PROBE_TIMEOUT_SECONDS) -> int | None:
    """Return the HTTP status code, or None when nothing HTTP answered.

    Redirects are not followed and the response body is never read.
    Certificates are not verified (this is only a probe, no data is used).
    """
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    try:
        async with aiohttp.ClientSession(timeout=client_timeout) as session:
            async with session.get(url, allow_redirects=False, ssl=False) as response:
                return response.status
    except (
        aiohttp.ClientError,
        aiohttp.http_exceptions.HttpProcessingError,
        asyncio.TimeoutError,
        OSError,
        ValueError,
    ):
        return None


async def _safe_fetch(fetch: FetchFunc, url: str) -> int | None:
    try:
        return await fetch(url)
    except Exception as exc:  # a failed probe must never stop the refresh
        logger.warning("Probe %s failed: %s", url, type(exc).__name__)
        return None


async def probe_port(host: str, port: int, fetch: FetchFunc | None = None) -> str | None:
    """Return "http" or "https" if the port is a web UI, otherwise None.

    Any HTTP answer counts (also 401, 403, 404). HTTP status 400 on plain http
    usually means "this is an https port", so https is tried before giving up.
    """
    fetch = fetch or fetch_status

    http_status = await _safe_fetch(fetch, f"http://{host}:{port}/")
    if http_status is not None and http_status != 400:
        return "http"

    https_status = await _safe_fetch(fetch, f"https://{host}:{port}/")
    if https_status is not None:
        return "https"

    if http_status is not None:
        return "http"

    return None


def _clean_name(value: str | None) -> str:
    return (value or "").strip()[:MAX_NAME_LENGTH]


def _is_true(value: str | None) -> bool:
    return (value or "").strip().lower() in ("true", "1", "yes")


def _safe_label_url(value: str | None) -> str | None:
    value = (value or "").strip()
    parsed = urlparse(value)
    if parsed.scheme in ("http", "https") and parsed.hostname and len(value) <= 500:
        return value
    return None


async def resolve_container_uis(
    container: dict,
    host: str,
    fetch: FetchFunc | None = None,
    semaphore: asyncio.Semaphore | None = None,
) -> dict:
    """Decide what the dashboard shows for one container (see spec sections 3, 3b, 3c).

    Returns {"name", "hidden", "uis": [{"name", "url", "port"}]}.
    """
    labels = container.get("labels") or {}
    display_name = _clean_name(labels.get(LABEL_NAME)) or container.get("name") or "unknown"
    result = {"name": display_name, "hidden": False, "uis": []}

    if _is_true(labels.get(LABEL_HIDE)):
        result["hidden"] = True
        return result

    label_url = _safe_label_url(labels.get(LABEL_URL))
    if labels.get(LABEL_URL) and label_url is None:
        logger.warning("Ignoring invalid dashboard.url on %s", container.get("name"))
    if label_url:
        result["uis"].append({"name": "Web UI", "url": label_url, "port": None})
        return result

    ports = [p["public"] for p in container.get("ports") or []]
    semaphore = semaphore or asyncio.Semaphore(MAX_PARALLEL_PROBES)

    async def check(port: int) -> str | None:
        async with semaphore:
            return await probe_port(host, port, fetch)

    schemes = await asyncio.gather(*(check(port) for port in ports))
    web_ports = [(port, scheme) for port, scheme in zip(ports, schemes) if scheme]

    for port, scheme in web_ports:
        custom = _clean_name(labels.get(f"{LABEL_PORT_PREFIX}{port}"))
        if custom:
            name = custom
        elif len(web_ports) == 1:
            name = "Web UI"
        else:
            name = str(port)
        result["uis"].append({"name": name, "url": f"{scheme}://{host}:{port}/", "port": port})

    return result
