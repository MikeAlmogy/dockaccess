"""Agent mode: a small read-only service that gives its entries to a main DockAccess (spec 2.2).

GET /health          -> {"status": "ok"}
GET /api/entries     -> the last scan; add ?refresh=1 to scan again first
If AGENT_TOKEN is set, /api/entries needs the header "Authorization: Bearer <token>".
The connection is plain HTTP: use it on a trusted network only.
"""
import asyncio
import hmac
import logging
import os
import time

from aiohttp import web

from sources import is_placeholder
from scan import ScanError, load_scan, run_scan, save_scan

logger = logging.getLogger(__name__)

MIN_SECONDS_BETWEEN_SCANS = 5


def _token_ok(request: web.Request, token: str) -> bool:
    if not token:
        return True
    header = request.headers.get("Authorization", "")
    supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
    return hmac.compare_digest(supplied.encode(), token.encode())


async def _scan(app: web.Application) -> None:
    async with app["scan_lock"]:
        scan = await app["scan_func"]()
        if app["config"].scan_path:
            try:
                save_scan(scan, app["config"].scan_path)
            except OSError as exc:
                logger.warning("Could not save the scan cache (%s). The agent keeps working from memory.", exc)
        app["data"]["scan"] = scan
        app["data"]["scanned_at"] = time.monotonic()


async def health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def entries(request: web.Request) -> web.Response:
    app = request.app
    if not _token_ok(request, app["token"]):
        return web.json_response({"status": "error", "message": "access refused"}, status=401)
    data = app["data"]
    wants_refresh = request.query.get("refresh") == "1"
    recent = time.monotonic() - data.get("scanned_at", -1e9) < MIN_SECONDS_BETWEEN_SCANS
    if data.get("scan") is None or (wants_refresh and not recent):
        try:
            await _scan(app)
        except ScanError as exc:
            logger.error("Scan failed: %s", exc)
            if data.get("scan") is None:
                return web.json_response({"status": "error", "message": "nothing could be scanned"}, status=502)
    scan = data["scan"]
    answer = {"generated_at": scan.get("generated_at", ""), "entries": scan.get("entries", [])}
    return web.json_response(answer, headers={"Cache-Control": "no-store"})


def create_agent_app(config, token: str = "", scan_func=None, background: bool = True) -> web.Application:
    app = web.Application()
    app["config"] = config
    app["token"] = token
    app["scan_func"] = scan_func or (
        lambda: run_scan(config.ws_url, config.api_key, config.proxy_url, config.host, config.host_id)
    )
    app["scan_lock"] = asyncio.Lock()
    app["data"] = {"scan": load_scan(config.scan_path) if config.scan_path else None}
    app.router.add_get("/health", health)
    app.router.add_get("/api/entries", entries)
    if background:
        app.cleanup_ctx.append(_periodic_scan)
    return app


async def _periodic_scan(app: web.Application):
    async def loop():
        while True:
            try:
                await _scan(app)
                logger.info("Scheduled scan succeeded")
            except Exception as exc:
                logger.error("Scheduled scan failed: %s", exc)
            await asyncio.sleep(app["config"].interval_hours * 3600)

    task = asyncio.create_task(loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def run_agent(config) -> None:
    token = os.getenv("AGENT_TOKEN", "").strip()
    if is_placeholder(token):
        raise SystemExit("AGENT_TOKEN still has the example text. Write a real token in the stack .env.")
    if not token:
        logger.warning("AGENT_TOKEN is empty: anyone on the network can read this server's list")
    try:
        port = int(os.getenv("PORT", "8890"))
    except ValueError:
        port = 8890
    web.run_app(create_agent_app(config, token), host="0.0.0.0", port=port)