"""One refresh: read TrueNAS apps (API) and Docker containers (read-only proxy) into a scan result.

The scan result is cached as JSON next to the user data. It holds only automatic entries;
manual entries and hide/rename overrides live in store.py and are applied when the page is built.
"""
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from docker_api import list_containers
from entries import TRUENAS_PROJECT_PREFIX, collect_docker_entries, merge_entries, truenas_entries

logger = logging.getLogger(__name__)

SCAN_FILE_NAME = "dashboard_scan.json"


class ScanError(Exception):
    """Nothing could be scanned at all."""


async def load_truenas(ws_url: str, api_key: str) -> tuple[dict, list[dict]]:
    # Imported here so the rest of the module works without the websockets package (tests).
    from truenas_api import TrueNASAPI
    from websocket_client import WebSocketClient

    client = WebSocketClient(ws_url, api_key)
    try:
        await client.connect()
        api = TrueNASAPI(client)
        system_info = await api.get_system_info()
        apps = await api.list_apps()
        return system_info, apps
    finally:
        await client.close()


def _problem(source: str, exc: Exception) -> str:
    return f"{source}: {type(exc).__name__}: {str(exc)[:200]}"


async def run_scan(
    ws_url: str,
    api_key: str,
    proxy_url: str,
    host: str,
    host_id: str = "nas",
    load_truenas_func=None,
    load_containers_func=None,
    fetch=None,
) -> dict:
    """Scan both sources. One failing source only adds a warning; both failing raises ScanError."""
    warnings: list[str] = []
    system_info: dict = {}
    apps: list[dict] = []
    truenas_ok = False
    docker_ok = False

    # Both empty = the TrueNAS API is switched off on purpose (not an error, no warning).
    truenas_wanted = bool(ws_url or api_key)
    if ws_url and api_key:
        try:
            system_info, apps = await (load_truenas_func or load_truenas)(ws_url, api_key)
            truenas_ok = True
        except Exception as exc:
            logger.error("TrueNAS scan failed: %s", exc)
            warnings.append(_problem("TrueNAS API", exc))
    elif truenas_wanted:
        warnings.append("TRUENAS_WS_URL or TRUENAS_API_KEY is not set: TrueNAS apps were not scanned")

    docker_entries: list[dict] = []
    if not proxy_url:
        warnings.append("DOCKER_PROXY_URL is not set: Docker containers were not scanned")
    elif not host:
        warnings.append("DASHBOARD_HOST is not set: Docker containers were not scanned")
    else:
        try:
            containers = await (load_containers_func or list_containers)(proxy_url)
            skip_apps = apps
            if truenas_wanted and not truenas_ok:
                # The API was configured but failed: still skip TrueNAS' own containers (no duplicates later).
                # With the API switched off on purpose, ix-* containers stay as normal Docker entries.
                skip_apps = [
                    {"id": c["project"][len(TRUENAS_PROJECT_PREFIX):]}
                    for c in containers
                    if (c.get("project") or "").startswith(TRUENAS_PROJECT_PREFIX)
                ]
            docker_entries = await collect_docker_entries(containers, skip_apps, host, host_id, fetch)
            docker_ok = True
        except Exception as exc:
            logger.error("Docker scan failed: %s", exc)
            warnings.append(_problem("Docker proxy", exc))

    if not truenas_ok and not docker_ok:
        raise ScanError("; ".join(warnings))

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "system_info": {
            "hostname": str(system_info.get("hostname") or ""),
            "version": str(system_info.get("version") or ""),
        },
        "entries": merge_entries(truenas_entries(apps), docker_entries),
        "warnings": warnings,
    }


def resolve_scan_path() -> str:
    from store import resolve_store_path

    explicit = os.getenv("DASHBOARD_SCAN_PATH", "").strip()
    return explicit or str(Path(resolve_store_path()).with_name(SCAN_FILE_NAME))


def save_scan(scan: dict, path: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".scan-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(scan, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_scan(path: str) -> dict | None:
    """The cached scan, or None when there is none yet or it is unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("Scan cache unreadable (%s); a refresh will recreate it", type(exc).__name__)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return None
    return data
