"""Liveness check for manual entries (spec section 4).

The status means "the address answers", not "the container is running".
  check "port": a TCP connection to host:port succeeds.
  check "http": an HTTP request gets an answer below 500 (401/403/404 count, 5xx does not).
Entries are checked in parallel; one dead address never delays or breaks the others.
"""
import asyncio
import copy
import logging
from typing import Awaitable, Callable
from urllib.parse import urlparse

from web_detect import fetch_status

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_SECONDS = 3
MAX_PARALLEL_CHECKS = 20

STATE_UP = "UP"
STATE_DOWN = "UNREACHABLE"

FetchFunc = Callable[[str], Awaitable[int | None]]
ConnectFunc = Callable[[str, int], Awaitable[bool]]


def host_and_port(url: str) -> tuple[str, int]:
    parsed = urlparse(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return parsed.hostname or "", port


async def tcp_connect(host: str, port: int, timeout: float = CHECK_TIMEOUT_SECONDS) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return True


async def check_entry(
    url: str,
    check: str,
    timeout: float = CHECK_TIMEOUT_SECONDS,
    fetch: FetchFunc | None = None,
    connect: ConnectFunc | None = None,
) -> str:
    """Return STATE_UP or STATE_DOWN. Never raises."""
    try:
        if check == "port":
            host, port = host_and_port(url)
            ok = await asyncio.wait_for(
                (connect or (lambda h, p: tcp_connect(h, p, timeout)))(host, port), timeout + 1
            )
        else:
            status = await asyncio.wait_for(
                (fetch or (lambda u: fetch_status(u, timeout)))(url), timeout + 1
            )
            ok = status is not None and status < 500
        return STATE_UP if ok else STATE_DOWN
    except Exception as exc:  # a failed check is just "unreachable"
        logger.warning("Check of %s failed: %s", url, type(exc).__name__)
        return STATE_DOWN


async def check_manual_entries(
    entries: list[dict],
    timeout: float = CHECK_TIMEOUT_SECONDS,
    fetch: FetchFunc | None = None,
    connect: ConnectFunc | None = None,
) -> list[dict]:
    """Return copies of the entries; manual ones get state UP or UNREACHABLE, others stay as they are."""
    semaphore = asyncio.Semaphore(MAX_PARALLEL_CHECKS)
    result = [copy.deepcopy(entry) for entry in entries]

    async def run(entry: dict) -> None:
        async with semaphore:
            url = entry["uis"][0]["url"] if entry.get("uis") else ""
            entry["state"] = await check_entry(
                url, entry.get("check", "http"), timeout, fetch, connect
            )

    await asyncio.gather(*(run(e) for e in result if e.get("source") == "manual"))
    return result
