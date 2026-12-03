"""Entries from other DockAccess servers (agents), spec 2.2.

The dashboard asks each server's agent for its entries (GET <url>/api/entries) when it
refreshes. If a server does not answer, its last known entries stay on the page, marked stale.
"""
import asyncio
import json
import logging
import os
import re
from urllib.parse import urlparse

import aiohttp

logger = logging.getLogger(__name__)

REMOTE_TIMEOUT = 10
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 1000
MAX_UIS = 20


class RemoteError(Exception):
    pass


def token_env_name(server_id: str) -> str:
    """Name of the environment variable that holds the agent token of one server."""
    return "AGENT_TOKEN_" + re.sub(r"[^A-Z0-9]", "_", server_id.upper())


def is_placeholder(token: str) -> bool:
    """The example files contain <WRITE TOKEN HERE>: that is not a real secret."""
    token = (token or "").strip()
    return token.startswith("<") and "TOKEN HERE" in token.upper()


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _safe_url(value) -> str:
    url = _text(value, 501)
    parsed = urlparse(url)
    if len(url) > 500 or parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    return url


def clean_entries(raw) -> list[dict]:
    """Keep only the known, well-formed fields of entries received from another server."""
    if not isinstance(raw, list):
        raise ValueError("entries must be a list")
    result = []
    for item in raw[:MAX_ENTRIES]:
        if not isinstance(item, dict):
            continue
        key = _text(item.get("key"), 150)
        name = _text(item.get("name"), 120)
        if not key or not name:
            continue
        uis = []
        raw_uis = item.get("uis") if isinstance(item.get("uis"), list) else []
        for ui in raw_uis[:MAX_UIS]:
            if not isinstance(ui, dict):
                continue
            url = _safe_url(ui.get("url"))
            if not url:
                continue
            port = ui.get("port")
            if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
                port = None
            uis.append({"name": _text(ui.get("name"), 60) or "Web UI", "url": url, "port": port})
        result.append(
            {
                "key": key,
                "name": name,
                "state": (_text(item.get("state"), 20) or "UNKNOWN").upper(),
                "source": "truenas" if item.get("source") == "truenas" else "docker",
                "hidden": item.get("hidden") is True,
                "uis": uis,
            }
        )
    return result


async def fetch_json(url: str, token: str, timeout: float):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
        async with session.get(url, headers=headers, allow_redirects=False) as response:
            if response.status in (401, 403):
                raise RemoteError("access refused (check the agent token)")
            if response.status != 200:
                raise RemoteError(f"HTTP {response.status}")
            body = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise RemoteError("answer too large")
            return json.loads(body)


def _as_remote(server: dict, entry: dict, stale: bool) -> dict:
    item = dict(entry)
    item["key"] = f"srv:{server['id']}:{entry['key']}"
    item["server"] = server["id"]
    item["server_name"] = server["name"]
    item["stale"] = stale
    return item


async def _collect_one(server, previous, fetch, refresh, timeout, environ):
    token = environ.get(token_env_name(server["id"]), "").strip()
    url = server["url"].rstrip("/") + "/api/entries" + ("?refresh=1" if refresh else "")
    status = {"id": server["id"], "name": server["name"], "ok": True, "stale": False, "error": "", "generated_at": ""}
    try:
        if is_placeholder(token):
            raise RemoteError(f"{token_env_name(server['id'])} still has the example text, write a real token")
        payload = await asyncio.wait_for(fetch(url, token, timeout), timeout + 2)
        if not isinstance(payload, dict):
            raise RemoteError("unexpected answer")
        cleaned = clean_entries(payload.get("entries"))
        status["generated_at"] = _text(payload.get("generated_at"), 40)
        return [_as_remote(server, e, False) for e in cleaned], status
    except asyncio.TimeoutError:
        error = "timed out"
    except RemoteError as exc:
        error = str(exc)
    except (aiohttp.ClientError, OSError):
        error = "could not connect"
    except ValueError:
        error = "unreadable answer"
    except Exception:
        logger.exception("Unexpected error while reading server %s", server["id"])
        error = "unexpected error"
    logger.warning("Server %s (%s): %s", server["id"], server["name"], error)
    old = previous.get(server["id"], [])
    status.update(ok=False, stale=bool(old), error=error)
    return [{**e, "stale": True} for e in old], status


async def collect_remote(
    servers: list[dict],
    previous: dict[str, list[dict]] | None = None,
    fetch=None,
    refresh: bool = True,
    timeout: float = REMOTE_TIMEOUT,
    environ=None,
) -> tuple[list[dict], list[dict]]:
    """Read all servers at the same time. Returns (entries, one status per server)."""
    results = await asyncio.gather(
        *(
            _collect_one(s, previous or {}, fetch or fetch_json, refresh, timeout, environ if environ is not None else os.environ)
            for s in servers
        )
    )
    entries = [e for part, _ in results for e in part]
    return entries, [status for _, status in results]