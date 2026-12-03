"""Build the list the page shows: scanned entries + manual entries, with overrides applied."""


def build_view(scan: dict | None, store, states: dict[str, str] | None = None) -> list[dict]:
    """Automatic entries first (scan order), then manual ones.

    states maps "manual:<id>" to UP / UNREACHABLE (from liveness.py); missing = UNKNOWN.
    """
    states = states or {}
    ids = {s["id"] for s in store.list_servers()}
    kept = [
        e for e in (scan or {}).get("entries", [])
        if not str(e.get("key", "")).startswith("srv:") or str(e["key"]).split(":", 2)[1] in ids
    ]
    automatic = store.apply(kept)
    manual = store.apply(store.manual_entries())
    for entry in manual:
        entry["state"] = states.get(entry["key"], "UNKNOWN")
    return automatic + manual
