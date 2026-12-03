"""Web server: dashboard page, refresh, edit API (spec sections 6 and 7)."""
import asyncio
import logging
import os
import time
from dataclasses import dataclass

from aiohttp import web

import auth as auth_module
from liveness import check_manual_entries
from render import render_page
from sources import collect_remote
from scan import ScanError, load_scan, resolve_scan_path, run_scan, save_scan
from store import Store
from view import build_view

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 16 * 1024


@dataclass
class Config:
    ws_url: str = ""
    api_key: str = ""
    proxy_url: str = ""
    host: str = ""
    host_id: str = "nas"
    interval_hours: int = 24
    scan_path: str = ""
    server_name: str = "This server"

    @classmethod
    def from_env(cls) -> "Config":
        try:
            interval = int(os.getenv("SCHEDULER_INTERVAL_HOURS", "24"))
        except ValueError:
            interval = 24
        return cls(
            ws_url=os.getenv("TRUENAS_WS_URL", "").strip(),
            api_key=os.getenv("TRUENAS_API_KEY", "").strip(),
            proxy_url=os.getenv("DOCKER_PROXY_URL", "").strip(),
            host=os.getenv("DASHBOARD_HOST", "").strip(),
            host_id=os.getenv("DASHBOARD_HOST_ID", "nas").strip() or "nas",
            interval_hours=interval if interval > 0 else 24,
            scan_path=resolve_scan_path(),
            server_name=(os.getenv("DASHBOARD_SERVER_NAME", "").strip() or "This server")[:60],
        )


def _error(message: str, status: int) -> web.Response:
    return web.json_response({"status": "error", "message": message}, status=status)


def _is_remote(entry: dict) -> bool:
    return str(entry.get("key", "")).startswith("srv:")


async def refresh_all(app: web.Application) -> None:
    """Scan this server and read the other servers, cache the result, check the manual entries.

    Raises ScanError only when nothing could be read and there are no other servers to show."""
    async with app["refresh_lock"]:
        app["data"]["dirty"] = False
        config = app["config"]
        servers = app["store"].list_servers()
        old = app["data"]["scan"] or {}
        old_entries = old.get("entries", [])

        local = None
        warnings: list[str] = []
        if config.proxy_url or config.ws_url or not servers:
            try:
                local = await app["scan_func"]()
            except ScanError as exc:
                if not servers:
                    raise
                logger.error("This server could not be scanned: %s", exc)
                warnings.append(f"{config.server_name}: could not be scanned, showing the last known list")
        if local is not None:
            local_entries = [
                {**e, "server": config.host_id, "server_name": config.server_name, "stale": False}
                for e in local["entries"]
            ]
            warnings = list(local.get("warnings", []))
        else:
            local_entries = [
                {"server": config.host_id, "server_name": config.server_name, **e, "stale": True}
                for e in old_entries
                if not _is_remote(e) and (config.proxy_url or config.ws_url)
            ]
            local = {
                "generated_at": old.get("generated_at") or time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
                "system_info": old.get("system_info", {}),
            }

        previous = {
            s["id"]: [e for e in old_entries if str(e.get("key", "")).startswith(f"srv:{s['id']}:")]
            for s in servers
        }
        remote_entries, statuses = await app["remote_func"](servers, previous)
        for status in statuses:
            if not status["ok"]:
                note = "showing the last known list" if status["stale"] else "nothing to show"
                warnings.append(f"{status['name']}: {status['error']}, {note}")

        scan = {
            "generated_at": local["generated_at"],
            "system_info": local.get("system_info", {}),
            "entries": local_entries + remote_entries,
            "warnings": warnings,
            "servers": statuses,
        }
        try:
            save_scan(scan, config.scan_path)
        except OSError as exc:
            logger.warning("Could not save the scan cache (%s). The page keeps working from memory.", exc)
        app["data"]["scan"] = scan
        checked = await app["check_func"](app["store"].manual_entries())
        app["data"]["states"] = {e["key"]: e["state"] for e in checked}
    if app["data"].get("dirty"):
        # the list of servers changed while this refresh was running: read again
        await refresh_all(app)


async def index(request: web.Request) -> web.Response:
    app = request.app
    auth = app["auth"]
    can_edit = auth.can_edit(request)
    edit_locked = auth.enabled("edit") and not can_edit
    show_logout = auth.enabled("view") or (auth.enabled("edit") and can_edit)
    entries = build_view(app["data"]["scan"], app["store"], app["data"]["states"])
    page = render_page(
        entries, app["data"]["scan"], can_edit, edit_locked, show_logout, app["store"].list_servers()
    )
    return web.Response(
        text=page,
        content_type="text/html",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


async def refresh(request: web.Request) -> web.Response:
    app = request.app
    if app["refresh_lock"].locked():
        return _error("A refresh is already running", 409)
    try:
        await refresh_all(app)
    except ScanError as exc:
        logger.error("Refresh failed: %s", exc)
        return _error(f"Nothing could be scanned: {exc}", 502)
    except Exception:
        logger.exception("Refresh failed")
        return _error("Refresh failed, see the server log", 500)
    return web.json_response({"status": "ok"})


async def _json_body(request: web.Request) -> dict:
    if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
        raise web.HTTPRequestEntityTooLarge(max_size=MAX_BODY_BYTES, actual_size=request.content_length)
    try:
        data = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="invalid JSON")
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="JSON object expected")
    return data


@web.middleware
async def error_middleware(request: web.Request, handler):
    try:
        return await handler(request)
    except web.HTTPException as exc:
        if request.path.startswith(auth_module.EDIT_PATH_PREFIX) and exc.status >= 400:
            return _error(exc.text or exc.reason, exc.status)
        raise


async def _check_one(app: web.Application, manual_id: str) -> None:
    key = f"manual:{manual_id}"
    entry = next((e for e in app["store"].manual_entries() if e["key"] == key), None)
    if entry is not None:
        checked = await app["check_func"]([entry])
        app["data"]["states"][key] = checked[0]["state"]


async def add_manual(request: web.Request) -> web.Response:
    data = await _json_body(request)
    try:
        entry = request.app["store"].add_manual(
            data.get("name"), data.get("url"), data.get("note", ""), data.get("check", "http")
        )
    except ValueError as exc:
        return _error(str(exc), 400)
    await _check_one(request.app, entry["id"])
    return web.json_response({"status": "ok", "id": entry["id"]})


async def update_manual(request: web.Request) -> web.Response:
    data = await _json_body(request)
    entry_id = request.match_info["id"]
    fields = {k: data[k] for k in ("name", "url", "note", "check") if k in data}
    try:
        request.app["store"].update_manual(entry_id, **fields)
    except KeyError:
        return _error("No such manual entry", 404)
    except ValueError as exc:
        return _error(str(exc), 400)
    await _check_one(request.app, entry_id)
    return web.json_response({"status": "ok"})


async def delete_manual(request: web.Request) -> web.Response:
    entry_id = request.match_info["id"]
    try:
        request.app["store"].delete_manual(entry_id)
    except KeyError:
        return _error("No such manual entry", 404)
    request.app["data"]["states"].pop(f"manual:{entry_id}", None)
    return web.json_response({"status": "ok"})


async def edit_entry(request: web.Request) -> web.Response:
    """Hide/show and rename for any entry. hidden: true/false/null, name: text or null (= original)."""
    app = request.app
    data = await _json_body(request)
    key = data.get("key")
    known = {e["key"] for e in build_view(app["data"]["scan"], app["store"], app["data"]["states"])}
    if key not in known:
        return _error("Unknown entry", 404)
    try:
        if "hidden" in data:
            if data["hidden"] is not None and not isinstance(data["hidden"], bool):
                return _error("hidden must be true, false or null", 400)
            app["store"].set_hidden(key, data["hidden"])
        if "name" in data:
            name = data["name"]
            if name is not None and not isinstance(name, str):
                return _error("name must be text or null", 400)
            app["store"].set_name(key, (name or "").strip() or None)
    except ValueError as exc:
        return _error(str(exc), 400)
    return web.json_response({"status": "ok"})


async def _refresh_after_change(app: web.Application) -> None:
    """Read the servers again after the list changed (skipped when a refresh is already running)."""
    if app["refresh_lock"].locked():
        app["data"]["dirty"] = True
        return
    try:
        await refresh_all(app)
    except Exception as exc:
        logger.error("Refresh after a server change failed: %s", exc)


async def add_server(request: web.Request) -> web.Response:
    data = await _json_body(request)
    try:
        server = request.app["store"].add_server(data.get("name"), data.get("url"))
    except ValueError as exc:
        return _error(str(exc), 400)
    await _refresh_after_change(request.app)
    return web.json_response({"status": "ok", "id": server["id"]})


async def update_server(request: web.Request) -> web.Response:
    data = await _json_body(request)
    fields = {k: data[k] for k in ("name", "url") if k in data}
    try:
        request.app["store"].update_server(request.match_info["id"], **fields)
    except KeyError:
        return _error("No such server", 404)
    except ValueError as exc:
        return _error(str(exc), 400)
    await _refresh_after_change(request.app)
    return web.json_response({"status": "ok"})


async def delete_server(request: web.Request) -> web.Response:
    try:
        request.app["store"].delete_server(request.match_info["id"])
    except KeyError:
        return _error("No such server", 404)
    await _refresh_after_change(request.app)
    return web.json_response({"status": "ok"})


def create_app(
    config: Config,
    auth: auth_module.Auth,
    store: Store,
    scan_func=None,
    check_func=None,
    background: bool = True,
    remote_func=None,
) -> web.Application:
    app = web.Application(middlewares=[error_middleware])
    app["config"] = config
    app["auth"] = auth
    app["store"] = store
    app["scan_func"] = scan_func or (
        lambda: run_scan(config.ws_url, config.api_key, config.proxy_url, config.host, config.host_id)
    )
    app["check_func"] = check_func or check_manual_entries
    app["remote_func"] = remote_func or (lambda servers, previous: collect_remote(servers, previous))
    app["refresh_lock"] = asyncio.Lock()
    app["data"] = {}
    app["data"]["scan"] = load_scan(config.scan_path) if config.scan_path else None
    app["data"]["states"] = {}

    app.router.add_get("/", index)
    app.router.add_post("/refresh", refresh)
    app.router.add_post("/api/edit/manual", add_manual)
    app.router.add_post("/api/edit/manual/{id}", update_manual)
    app.router.add_delete("/api/edit/manual/{id}", delete_manual)
    app.router.add_post("/api/edit/entry", edit_entry)
    app.router.add_post("/api/edit/server", add_server)
    app.router.add_post("/api/edit/server/{id}", update_server)
    app.router.add_delete("/api/edit/server/{id}", delete_server)
    auth_module.install(app, auth)

    if background:
        app.cleanup_ctx.append(_periodic_refresh)
    return app


async def _periodic_refresh(app: web.Application):
    async def loop():
        while True:
            try:
                await refresh_all(app)
                logger.info("Scheduled refresh succeeded")
            except Exception as exc:
                logger.error("Scheduled refresh failed: %s", exc)
            await asyncio.sleep(app["config"].interval_hours * 3600)

    task = asyncio.create_task(loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        port = int(os.getenv("PORT", "8080"))
    except ValueError:
        port = 8080
    config = Config.from_env()
    if os.getenv("DASHBOARD_MODE", "").strip().lower() == "agent":
        from agent import run_agent

        run_agent(config)
        return
    app = create_app(config, auth_module.Auth.from_env(), Store())
    web.run_app(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
