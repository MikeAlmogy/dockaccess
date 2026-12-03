import sys
import unittest
from pathlib import Path

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import auth as auth_module  # noqa: E402
from auth import Auth, RateLimiter, safe_next  # noqa: E402

HTML = {"Accept": "text/html"}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def make_app(auth):
    async def page(request):
        return web.Response(text="dashboard")

    async def edit(request):
        return web.json_response({"status": "ok"})

    app = web.Application()
    app.router.add_get("/", page)
    app.router.add_get("/refresh", page)
    app.router.add_get("/api/edit/x", edit)
    app.router.add_post("/api/edit/x", edit)
    auth_module.install(app, auth)
    return app


class AuthCase(unittest.IsolatedAsyncioTestCase):
    async def client(self, view="", edit="", clock=None):
        self.clock = clock or Clock()
        self.auth = Auth(view, edit, clock=self.clock, limiter=RateLimiter(clock=self.clock))
        client = TestClient(TestServer(make_app(self.auth)), cookie_jar=aiohttp.CookieJar(unsafe=True))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def login(self, client, role, password, next_url="/"):
        return await client.post(
            "/login", data={"role": role, "password": password, "next": next_url}, allow_redirects=False
        )


class OpenTests(AuthCase):
    async def test_no_passwords_everything_open(self):
        c = await self.client()
        self.assertEqual((await c.get("/")).status, 200)
        self.assertEqual((await c.get("/api/edit/x")).status, 200)
        self.assertEqual((await c.post("/api/edit/x")).status, 200)

    async def test_login_page_for_a_disabled_role_just_redirects(self):
        c = await self.client()
        r = await c.get("/login?role=edit&next=/", allow_redirects=False)
        self.assertEqual((r.status, r.headers["Location"]), (302, "/"))


class ViewPasswordTests(AuthCase):
    async def test_locked_until_login(self):
        c = await self.client(view="secret")
        r = await c.get("/", headers=HTML, allow_redirects=False)
        self.assertEqual(r.status, 302)
        self.assertTrue(r.headers["Location"].startswith("/login?role=view"))
        r = await c.get("/refresh")  # not a browser page request
        self.assertEqual(r.status, 401)
        self.assertEqual((await c.get("/api/edit/x")).status, 401)

    async def test_wrong_then_right_password(self):
        c = await self.client(view="secret")
        r = await self.login(c, "view", "nope")
        self.assertEqual(r.status, 401)
        body = await r.text()
        self.assertIn("Wrong password", body)
        self.assertNotIn("nope", body)
        self.assertEqual((await c.get("/")).status, 401)
        r = await self.login(c, "view", "secret", "/refresh")
        self.assertEqual((r.status, r.headers["Location"]), (303, "/refresh"))
        self.assertEqual((await c.get("/")).status, 200)
        self.assertEqual((await c.get("/api/edit/x")).status, 200)  # edit is open

    async def test_cookie_flags(self):
        c = await self.client(view="secret")
        r = await self.login(c, "view", "secret")
        cookie = r.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn("Secure", cookie)
        r = await c.post(
            "/login", data={"role": "view", "password": "secret"},
            headers={"X-Forwarded-Proto": "https"}, allow_redirects=False,
        )
        self.assertIn("Secure", r.headers["Set-Cookie"])

    async def test_logout_clears_the_session(self):
        c = await self.client(view="secret")
        await self.login(c, "view", "secret")
        self.assertEqual((await c.get("/")).status, 200)
        await c.post("/logout", allow_redirects=False)
        self.assertEqual((await c.get("/")).status, 401)


class EditPasswordTests(AuthCase):
    async def test_view_open_edit_locked(self):
        c = await self.client(edit="boss")
        self.assertEqual((await c.get("/")).status, 200)
        r = await c.get("/api/edit/x")
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json())["login"], "/login?role=edit")
        self.assertEqual((await c.post("/api/edit/x")).status, 403)
        await self.login(c, "edit", "boss")
        self.assertEqual((await c.get("/api/edit/x")).status, 200)
        self.assertEqual((await c.post("/api/edit/x")).status, 200)


class BothPasswordsTests(AuthCase):
    async def test_roles_are_separate(self):
        c = await self.client(view="v", edit="e")
        await self.login(c, "view", "v")
        self.assertEqual((await c.get("/")).status, 200)
        self.assertEqual((await c.get("/api/edit/x")).status, 403)  # view password is not enough
        self.assertEqual((await self.login(c, "edit", "v")).status, 401)
        await self.login(c, "edit", "e")
        self.assertEqual((await c.get("/api/edit/x")).status, 200)

    async def test_edit_password_alone_also_opens_viewing(self):
        c = await self.client(view="v", edit="e")
        await self.login(c, "edit", "e")
        self.assertEqual((await c.get("/")).status, 200)
        self.assertEqual((await c.get("/api/edit/x")).status, 200)


class ForgedSessionTests(AuthCase):
    async def test_forged_and_malformed_cookies_are_rejected(self):
        c = await self.client(view="v")
        for value in ("9999999999.deadbeef", "garbage", "", "abc.def", "-5.aa", "9999999999."):
            r = await c.get("/", cookies={"dash_view": value})
            self.assertEqual(r.status, 401, value)

    async def test_expired_session_is_rejected(self):
        c = await self.client(view="v")
        await self.login(c, "view", "v")
        self.assertEqual((await c.get("/")).status, 200)
        self.clock.now += auth_module.SESSION_SECONDS + 10
        self.assertEqual((await c.get("/")).status, 401)

    async def test_view_token_does_not_work_as_edit_token(self):
        c = await self.client(view="same", edit="same")  # even with identical passwords
        token = self.auth.make_token("view")
        r = await c.get("/api/edit/x", cookies={"dash_view": token, "dash_edit": token})
        self.assertEqual(r.status, 403)

    async def test_changing_the_password_logs_everyone_out(self):
        c = await self.client(view="old")
        token = self.auth.make_token("view")
        self.assertEqual((await c.get("/", cookies={"dash_view": token})).status, 200)
        c2 = await self.client(view="new")
        self.assertEqual((await c2.get("/", cookies={"dash_view": token})).status, 401)


class BruteForceTests(AuthCase):
    async def test_lockout_after_five_failures_then_recovery(self):
        c = await self.client(view="secret")
        for _ in range(5):
            self.assertEqual((await self.login(c, "view", "bad")).status, 401)
        self.assertEqual((await self.login(c, "view", "secret")).status, 429)  # even the right one
        self.clock.now += 301
        self.assertEqual((await self.login(c, "view", "secret")).status, 303)

    async def test_success_resets_the_counter(self):
        c = await self.client(view="secret")
        for _ in range(4):
            await self.login(c, "view", "bad")
        await self.login(c, "view", "secret")
        for _ in range(4):
            self.assertEqual((await self.login(c, "view", "bad")).status, 401)


class SafetyTests(AuthCase):
    def test_safe_next(self):
        self.assertEqual(safe_next("/ok?a=1"), "/ok?a=1")
        for bad in ("//evil.com", "http://evil.com", "javascript:x", "/\\evil.com", "", None):
            self.assertEqual(safe_next(bad), "/")

    async def test_login_redirect_cannot_leave_the_site(self):
        c = await self.client(view="v")
        r = await self.login(c, "view", "v", "//evil.com")
        self.assertEqual(r.headers["Location"], "/")

    async def test_next_is_escaped_in_the_login_page(self):
        c = await self.client(view="v")
        r = await c.get('/login?role=view&next=/"><script>alert(1)</script>')
        body = await r.text()
        self.assertNotIn("<script>", body)

    async def test_foreign_origin_is_refused_for_changes(self):
        c = await self.client(edit="e")
        await self.login(c, "edit", "e")
        r = await c.post("/api/edit/x", headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        host = f"http://{c.server.host}:{c.server.port}"
        r = await c.post("/api/edit/x", headers={"Origin": host})
        self.assertEqual(r.status, 200)
        r = await c.post("/login", data={"role": "edit", "password": "e"},
                         headers={"Origin": "http://evil.example"}, allow_redirects=False)
        self.assertEqual(r.status, 403)

    async def test_unknown_role_is_rejected(self):
        c = await self.client(view="v")
        self.assertEqual((await self.login(c, "admin", "v")).status, 400)
        self.assertEqual((await self.login(c, "edit", "v")).status, 400)  # edit not enabled

    async def test_from_env(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"DASHBOARD_VIEW_PASSWORD": " v ", "DASHBOARD_EDIT_PASSWORD": ""}):
            a = Auth.from_env()
        self.assertTrue(a.enabled("view"))
        self.assertFalse(a.enabled("edit"))
        self.assertTrue(a.check_password("view", "v"))
        self.assertFalse(a.check_password("edit", ""))


if __name__ == "__main__":
    unittest.main()
