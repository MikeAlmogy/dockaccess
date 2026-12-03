"""Build the unified dashboard entries (spec sections 3 and 5).

An entry looks like:
{
  "key": "truenas:scrutiny" | "docker:<host_id>:<container name>",   # stable id for hide/rename (step 8)
  "name": str, "state": "RUNNING", "source": "truenas" | "docker",
  "hidden": bool,
  "uis": [{"name": str, "url": str, "port": int | None}],
}
"""
import asyncio
import logging

from web_detect import FetchFunc, resolve_container_uis

logger = logging.getLogger(__name__)

TRUENAS_PROJECT_PREFIX = "ix-"


def truenas_entries(apps: list[dict]) -> list[dict]:
    """Entries for the TrueNAS apps (same data as v1.0.0, names come from the API)."""
    entries = []
    for app in apps:
        app_id = app.get("id") or app.get("name") or "unknown"
        entries.append(
            {
                "key": f"truenas:{app_id}",
                "name": app.get("name") or app_id,
                "state": str(app.get("state") or "UNKNOWN").upper(),
                "source": "truenas",
                "hidden": False,
                "uis": [
                    {"name": p["name"], "url": p["url"], "port": None}
                    for p in app.get("portals") or []
                ],
            }
        )
    return entries


def belongs_to_truenas_app(container: dict, truenas_ids: set[str]) -> bool:
    """TrueNAS runs every app as compose project "ix-<app id>"; the API already covers them."""
    project = container.get("project") or ""
    return project.startswith(TRUENAS_PROJECT_PREFIX) and project[
        len(TRUENAS_PROJECT_PREFIX) :
    ] in truenas_ids


async def collect_docker_entries(
    containers: list[dict],
    apps: list[dict],
    host: str,
    host_id: str = "nas",
    fetch: FetchFunc | None = None,
) -> list[dict]:
    """Entries for Docker containers that have a web UI (or are hidden by a label)."""
    truenas_ids = {str(app.get("id")) for app in apps if app.get("id")}
    candidates = [c for c in containers if not belongs_to_truenas_app(c, truenas_ids)]

    semaphore = asyncio.Semaphore(20)
    resolved = await asyncio.gather(
        *(resolve_container_uis(c, host, fetch, semaphore) for c in candidates)
    )

    entries = []
    for container, info in zip(candidates, resolved):
        if not info["uis"] and not info["hidden"]:
            continue  # no web UI: not shown
        entries.append(
            {
                "key": f"docker:{host_id}:{container['name']}",
                "name": info["name"],
                "state": str(container.get("state") or "unknown").upper(),
                "source": "docker",
                "hidden": info["hidden"],
                "uis": info["uis"],
            }
        )

    entries.sort(key=lambda entry: entry["name"].lower())
    return entries


def merge_entries(truenas: list[dict], docker: list[dict]) -> list[dict]:
    """TrueNAS apps first (API order), then Docker entries sorted by name. Keys stay unique."""
    merged: list[dict] = []
    seen: set[str] = set()
    for entry in truenas + docker:
        if entry["key"] in seen:
            logger.warning("Duplicate entry key skipped: %s", entry["key"])
            continue
        seen.add(entry["key"])
        merged.append(entry)
    return merged
