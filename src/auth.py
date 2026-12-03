"""Optional passwords (spec section 6).

Two optional passwords from the environment (empty = that area is open):
  DASHBOARD_VIEW_PASSWORD  protects viewing the dashboard
  DASHBOARD_EDIT_PASSWORD  protects edit mode (paths under /api/edit)
The edit password also gives view access. The view password does not give edit access.

Session cookie = "<expiry>.<hmac>", signed with a key derived from the role and the password itself,
so nothing extra is stored, sessions survive restarts, and changing a password logs everyone out.
"""
import hashlib
import hmac
import html
import logging
import os
import time
from urllib.parse import quote, urlparse

from aiohttp import web

logger = logging.getLogger(__name__)

COOKIE_NAMES = {"view": "dash_view", "edit": "dash_edit"}
SESSION_SECONDS = 30 * 24 * 3600
EDIT_PATH_PREFIX = "/api/edit"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
MAX_PASSWORD_LENGTH = 200


class RateLimiter:
    """Blocks an address for `lockout` seconds after `max_failures` wrong passwords within `window`."""

    def __init__(self, max_failures=5, window=300, lockout=300, clock=time.monotonic):
        self.max_failures, self.window, self.lockout, self.clock = max_failures, window, lockout, clock
        self._failures: dict[str, list[float]] = {}
        self._blocked_until: dict[str, float] = {}

    def blocked(self, ip: str) -> bool:
        until = self._blocked_until.get(ip)
        if until is None:
            return False
        if self.clock() >= until:
            self._blocked_until.pop(ip, None)
            self._failures.pop(ip, None)
            return False
        return True

    def failure(self, ip: str) -> None:
        now = self.clock()
        recent = [t for t in self._failures.get(ip, []) if now - t < self.window] + [now]
        self._failures[ip] = recent
        if len(recent) >= self.max_failures:
            self._blocked_until[ip] = now + self.lockout

    def success(self, ip: str) -> None:
        self._failures.pop(ip, None)


class Auth:
    def __init__(self, view_password="", edit_password="", clock=time.time, limiter=None):
        self.passwords = {
            "view": (view_password or "").strip(),
            "edit": (edit_password or "").strip(),
        }
        self.clock = clock
        self.limiter = limiter or RateLimiter()

    @classmethod
    def from_env(cls) -> "Auth":
        return cls(
            os.getenv("DASHBOARD_VIEW_PASSWORD", ""), os.getenv("DASHBOARD_EDIT_PASSWORD", "")
        )

    def enabled(self, role: str) -> bool:
        return bool(self.passwords.get(role))

    # ---------- tokens ----------
    def _key(self, role: str) -> bytes:
        return hashlib.sha256(f"dashboard-session-v1:{role}:{self.passwords[role]}".encode()).digest()

    def _sign(self, role: str, expiry: int) -> str:
        return hmac.new(self._key(role), f"{role}:{expiry}".encode(), hashlib.sha256).hexdigest()

    def make_token(self, role: str) -> str:
        expiry = int(self.clock()) + SESSION_SECONDS
        return f"{expiry}.{self._sign(role, expiry)}"

    def valid_token(self, role: str, token: str | None) -> bool:
        if not self.enabled(role) or not token or "." not in token:
            return False
        expiry_text, _, signature = token.partition(".")
        if not expiry_text.isdigit():
            return False
        expiry = int(expiry_text)
        if expiry < self.clock():
            return False
        return hmac.compare_digest(signature, self._sign(role, expiry))

    def check_password(self, role: str, password: str) -> bool:
        if not self.enabled(role) or len(password) > MAX_PASSWORD_LENGTH:
            return False
        return hmac.compare_digest(
            hashlib.sha256(password.encode()).digest(),
            hashlib.sha256(self.passwords[role].encode()).digest(),
        )

    # ---------- permissions ----------
    def _cookie_ok(self, request: web.Request, role: str) -> bool:
        return self.valid_token(role, request.cookies.get(COOKIE_NAMES[role]))

    def can_view(self, request: web.Request) -> bool:
        if not self.enabled("view"):
            return True
        return self._cookie_ok(request, "view") or self._cookie_ok(request, "edit")

    def can_edit(self, request: web.Request) -> bool:
        if not self.can_view(request):
            return False
        return not self.enabled("edit") or self._cookie_ok(request, "edit")

    @staticmethod
    def origin_ok(request: web.Request) -> bool:
        """Simple CSRF guard: a browser Origin header, when present, must be this site."""
        origin = request.headers.get("Origin")
        return origin is None or urlparse(origin).netloc == request.host


def safe_next(value: str | None) -> str:
    value = (value or "/").strip()
    if value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return "/"


def render_login_page(role: str, next_url: str, error: str = "") -> str:
    title = "Edit mode" if role == "edit" else "DockAccess"
    message = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} - sign in</title>
<style>body{{font-family:system-ui,sans-serif;background:#111827;color:#e5e7eb;display:flex;justify-content:center;padding-top:15vh}}
form{{background:#1f2937;padding:24px;border-radius:12px;min-width:280px}}input,button{{width:100%;box-sizing:border-box;padding:10px;margin-top:12px;border-radius:8px;border:0;font-size:16px}}
button{{background:#4338ca;color:#fff;cursor:pointer}}.err{{color:#fca5a5}}</style></head>
<body><form method="post" action="/login"><h2>{html.escape(title)}</h2>{message}
<input type="hidden" name="role" value="{html.escape(role)}"><input type="hidden" name="next" value="{html.escape(next_url)}">
<input type="password" name="password" placeholder="Password" autofocus required>
<button type="submit">Sign in</button></form></body></html>"""


def _is_https(request: web.Request) -> bool:
    return request.secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"


def install(app: web.Application, auth: Auth) -> None:
    """Add the login routes and the permission middleware to an aiohttp app."""

    def role_of(request_value: str) -> str | None:
        return request_value if request_value in COOKIE_NAMES and auth.enabled(request_value) else None

    async def login_get(request: web.Request) -> web.Response:
        role = role_of(request.query.get("role", "view"))
        next_url = safe_next(request.query.get("next"))
        if role is None:
            raise web.HTTPFound(next_url)
        return web.Response(text=render_login_page(role, next_url), content_type="text/html")

    async def login_post(request: web.Request) -> web.Response:
        if not auth.origin_ok(request):
            return web.json_response({"status": "error", "message": "bad origin"}, status=403)
        data = await request.post()
        role = role_of(str(data.get("role", "view")))
        next_url = safe_next(str(data.get("next", "/")))
        if role is None:
            return web.json_response({"status": "error", "message": "unknown role"}, status=400)

        ip = request.remote or "?"
        if auth.limiter.blocked(ip):
            return web.Response(
                text=render_login_page(role, next_url, "Too many attempts. Try again later."),
                content_type="text/html",
                status=429,
            )

        if not auth.check_password(role, str(data.get("password", ""))):
            auth.limiter.failure(ip)
            logger.warning("Failed %s login from %s", role, ip)
            return web.Response(
                text=render_login_page(role, next_url, "Wrong password."),
                content_type="text/html",
                status=401,
            )

        auth.limiter.success(ip)
        response = web.HTTPSeeOther(next_url)
        response.set_cookie(
            COOKIE_NAMES[role],
            auth.make_token(role),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="Strict",
            secure=_is_https(request),
            path="/",
        )
        raise response

    async def logout(request: web.Request) -> web.Response:
        if not auth.origin_ok(request):
            return web.json_response({"status": "error", "message": "bad origin"}, status=403)
        response = web.HTTPSeeOther("/")
        for name in COOKIE_NAMES.values():
            response.del_cookie(name, path="/")
        raise response

    @web.middleware
    async def middleware(request: web.Request, handler):
        if request.path in ("/login", "/logout"):
            return await handler(request)

        if request.method not in SAFE_METHODS and not auth.origin_ok(request):
            return web.json_response({"status": "error", "message": "bad origin"}, status=403)

        if not auth.can_view(request):
            if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
                target = quote(request.path_qs, safe="/")
                raise web.HTTPFound(f"/login?role=view&next={target}")
            return web.json_response(
                {"status": "error", "message": "sign in required", "login": "/login?role=view"},
                status=401,
            )

        if request.path.startswith(EDIT_PATH_PREFIX) and not auth.can_edit(request):
            return web.json_response(
                {"status": "error", "message": "edit password required", "login": "/login?role=edit"},
                status=403,
            )

        return await handler(request)

    app.middlewares.append(middleware)
    app.router.add_get("/login", login_get)
    app.router.add_post("/login", login_post)
    app.router.add_post("/logout", logout)
