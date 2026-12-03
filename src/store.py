"""Persistent user data (spec sections 4 and 5), stored as JSON under data/.

The refresh never touches this file. Layout:
{
  "version": 1,
  "manual": [{"id", "name", "url", "note", "check"}],
  "overrides": {"<entry key>": {"hidden": bool, "name": str}},
  "servers": [{"id", "name", "url"}]   (other DockAccess agents, added in 2.2.0)
}
"""
import copy
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

DEFAULT_PATH = "/data/dashboard_data.json"
MAX_NAME = 60
MAX_URL = 500
MAX_NOTE = 200
CHECK_TYPES = ("http", "port")
MAX_MANUAL_ENTRIES = 500
MAX_SERVERS = 50


def resolve_store_path() -> str:
    return os.getenv("DASHBOARD_DATA_PATH", DEFAULT_PATH).strip() or DEFAULT_PATH


def _clean_name(value) -> str:
    name = str(value or "").strip()
    if not name or len(name) > MAX_NAME:
        raise ValueError(f"name must be 1 to {MAX_NAME} characters")
    return name


def _clean_url(value) -> str:
    url = str(value or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or len(url) > MAX_URL:
        raise ValueError("url must be http:// or https:// (up to 500 characters)")
    return url


def _clean_note(value) -> str:
    note = str(value or "").strip()
    if len(note) > MAX_NOTE:
        raise ValueError(f"note must be at most {MAX_NOTE} characters")
    return note


def _clean_check(value) -> str:
    check = str(value or "http").strip().lower()
    if check not in CHECK_TYPES:
        raise ValueError("check must be 'http' or 'port'")
    return check


def _empty() -> dict:
    return {"version": 1, "manual": [], "overrides": {}, "servers": []}


class Store:
    def __init__(self, path: str | None = None) -> None:
        self.path = Path(path or resolve_store_path())
        self._lock = threading.RLock()
        self._data = self._load()

    # ---------- file handling ----------
    def _load(self) -> dict:
        if not self.path.exists():
            return _empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("manual", []), list)
                or not isinstance(data.get("overrides", {}), dict)
                or not isinstance(data.get("servers", []), list)
            ):
                raise ValueError("unexpected structure")
        except (OSError, ValueError) as exc:
            backup = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}")
            try:
                os.replace(self.path, backup)
                logger.error("Data file unreadable (%s). Kept as %s, starting empty.", exc, backup)
            except OSError:
                logger.error("Data file unreadable (%s) and could not be moved.", exc)
            return _empty()
        data.setdefault("version", 1)
        data.setdefault("manual", [])
        data.setdefault("overrides", {})
        data["servers"] = [
            s for s in data.get("servers", [])
            if isinstance(s, dict) and all(isinstance(s.get(k), str) and s.get(k) for k in ("id", "name", "url"))
        ]
        return data

    def _save(self) -> None:
        """Atomic write: temp file in the same folder, flush to disk, then replace."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _commit(self, mutate) -> None:
        """Apply a change to a copy; keep it in memory only if the file was written."""
        backup = copy.deepcopy(self._data)
        try:
            mutate()
            self._save()
        except BaseException:
            self._data = backup
            raise

    # ---------- manual entries ----------
    def list_manual(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._data["manual"])

    def add_manual(self, name, url, note="", check="http") -> dict:
        with self._lock:
            if len(self._data["manual"]) >= MAX_MANUAL_ENTRIES:
                raise ValueError("too many manual entries")
            entry = {
                "id": uuid.uuid4().hex[:8],
                "name": _clean_name(name),
                "url": _clean_url(url),
                "note": _clean_note(note),
                "check": _clean_check(check),
            }
            self._commit(lambda: self._data["manual"].append(entry))
            return dict(entry)

    def update_manual(self, entry_id: str, **fields) -> dict:
        cleaners = {"name": _clean_name, "url": _clean_url, "note": _clean_note, "check": _clean_check}
        unknown = set(fields) - set(cleaners)
        if unknown:
            raise ValueError(f"unknown fields: {sorted(unknown)}")
        with self._lock:
            entry = next((e for e in self._data["manual"] if e["id"] == entry_id), None)
            if entry is None:
                raise KeyError(entry_id)
            cleaned = {key: cleaners[key](value) for key, value in fields.items()}
            self._commit(lambda: entry.update(cleaned))
            return dict(entry)

    def delete_manual(self, entry_id: str) -> None:
        with self._lock:
            if not any(e["id"] == entry_id for e in self._data["manual"]):
                raise KeyError(entry_id)

            def mutate():
                self._data["manual"] = [e for e in self._data["manual"] if e["id"] != entry_id]
                self._data["overrides"].pop(f"manual:{entry_id}", None)

            self._commit(mutate)

    # ---------- other servers (agents) ----------
    def list_servers(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._data["servers"])

    def _server_id(self, name: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "server"
        taken = {s["id"] for s in self._data["servers"]}
        candidate, number = base, 2
        while candidate in taken:
            candidate = f"{base}-{number}"
            number += 1
        return candidate

    def add_server(self, name, url) -> dict:
        with self._lock:
            if len(self._data["servers"]) >= MAX_SERVERS:
                raise ValueError("too many servers")
            clean_name = _clean_name(name)
            server = {
                "id": self._server_id(clean_name),
                "name": clean_name,
                "url": _clean_url(url).rstrip("/"),
            }
            self._commit(lambda: self._data["servers"].append(server))
            return dict(server)

    def update_server(self, server_id: str, **fields) -> dict:
        cleaners = {"name": _clean_name, "url": lambda v: _clean_url(v).rstrip("/")}
        unknown = set(fields) - set(cleaners)
        if unknown:
            raise ValueError(f"unknown fields: {sorted(unknown)}")
        with self._lock:
            server = next((s for s in self._data["servers"] if s["id"] == server_id), None)
            if server is None:
                raise KeyError(server_id)
            cleaned = {key: cleaners[key](value) for key, value in fields.items()}
            self._commit(lambda: server.update(cleaned))
            return dict(server)

    def delete_server(self, server_id: str) -> None:
        with self._lock:
            if not any(s["id"] == server_id for s in self._data["servers"]):
                raise KeyError(server_id)
            prefix = f"srv:{server_id}:"

            def mutate():
                self._data["servers"] = [s for s in self._data["servers"] if s["id"] != server_id]
                overrides = self._data["overrides"]
                for key in [k for k in overrides if k.startswith(prefix)]:
                    overrides.pop(key)

            self._commit(mutate)

    # ---------- overrides (hide/show, rename) for any entry key ----------
    def set_hidden(self, key: str, hidden: bool | None) -> None:
        """True = hide, False = show (beats a dashboard.hide label), None = back to default."""
        self._set_override(key, "hidden", None if hidden is None else bool(hidden))

    def set_name(self, key: str, name: str | None) -> None:
        self._set_override(key, "name", None if name is None else _clean_name(name))

    def _set_override(self, key: str, field: str, value) -> None:
        key = str(key or "").strip()
        if not key or len(key) > 200:
            raise ValueError("invalid entry key")
        with self._lock:

            def mutate():
                overrides = self._data["overrides"]
                item = overrides.setdefault(key, {})
                if value is None:
                    item.pop(field, None)
                else:
                    item[field] = value
                if not item:
                    overrides.pop(key, None)

            self._commit(mutate)

    def overrides(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data["overrides"])

    # ---------- use in the dashboard ----------
    def manual_entries(self) -> list[dict]:
        """Manual entries in the same shape as the automatic ones (see entries.py)."""
        return [
            {
                "key": f"manual:{e['id']}",
                "name": e["name"],
                "state": "UNKNOWN",
                "source": "manual",
                "hidden": False,
                "note": e.get("note", ""),
                "check": e.get("check", "http"),
                "uis": [{"name": "Web UI", "url": e["url"], "port": None}],
            }
            for e in self.list_manual()
        ]

    def apply(self, entries: list[dict]) -> list[dict]:
        """Return copies of the entries with hide/show and rename overrides applied."""
        overrides = self.overrides()
        result = []
        for entry in entries:
            item = copy.deepcopy(entry)
            item["original_name"] = item["name"]
            override = overrides.get(item["key"], {})
            if "name" in override:
                item["name"] = override["name"]
            if "hidden" in override:
                item["hidden"] = override["hidden"]
            result.append(item)
        return result
