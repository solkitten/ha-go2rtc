import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest

from aiohttp import ClientSession, DummyCookieJar, CookieJar, web
from aiohttp.test_utils import TestClient, TestServer

# This also installs the HA stand-ins for standalone tests.
from test_panel import Go2RTCError
from custom_components.go2rtc_panel.proxy import Bridge, CONNECT, VIEW, UPSTREAM_COOKIE


class TestProxy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.is_admin = True
        self.last_cookie = None
        self.last_original = None

        async def route(req):
            self.last_cookie = req.cookies.get("go2rtc_session")
            self.last_original = req.headers.get("Origin")
            if req.path == "/rtc/api/ws":
                ws = web.WebSocketResponse()
                await ws.prepare(req)
                async for message in ws:
                    await ws.send_bytes(message.data)
                return ws
            if req.path == "/rtc/":
                raise web.HTTPSeeOther("/rtc/login.html")
            if req.path == "/rtc/external.html":
                raise web.HTTPSeeOther("https://example.test/")
            if req.path == "/rtc/api/auth/logout":
                response = web.HTTPSeeOther("/rtc/login.html")
                response.del_cookie("go2rtc_session")
                raise response
            if req.method == "POST":
                params = await req.post()
                if params.get("password") != "fixture":
                    raise web.HTTPUnauthorized()
                res = web.HTTPSeeOther("/rtc/")
                res.set_cookie("go2rtc_session", "x" * 43)
                raise res
            return web.Response(text="<form></form>", content_type="text/html", headers=[
                ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
                ("Content-Security-Policy", "frame-ancestors 'none'; style-src 'self'"),
            ])

        upstream_app = web.Application()
        upstream_app.router.add_route("*", "/{tail:.*}", route)
        server = TestServer(upstream_app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.upstream = str(server.make_url("/rtc"))

        async def is_admin(user):
            return self.is_admin and user == "admin"

        self.http = ClientSession(cookie_jar=DummyCookieJar())
        self.addAsyncCleanup(self.http.close)
        self.bridge = Bridge(self.http, self.upstream, is_admin)
        app = web.Application(client_max_size=4 * 1024 * 1024)
        app.router.add_post(CONNECT, self.bridge.connect)
        app.router.add_route("*", VIEW + "{browser}/{pane}/{tail:.*}", self.bridge.proxy)
        self.http_client = TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True))
        await self.http_client.start_server()
        self.addAsyncCleanup(self.http_client.close)
        self.origin = str(self.http_client.make_url("/").origin())
        self.same = {"Origin": self.origin, "Sec-Fetch-Site": "same-origin"}

    async def open_panel(self, resume=None, tab=None):
        lease, params = self.bridge.lease("admin", resume, tab)
        async with self.http_client.post(CONNECT, data={"ticket": params["ticket"]},
                                         headers=self.same, allow_redirects=False) as response:
            self.assertEqual(response.status, 303)
            return lease, params, response.headers["Location"]

    async def test_roles_and_revocation(self):
        async with self.http_client.get(VIEW + "missing/missing/") as response:
            self.assertEqual(response.status, 401)
        lease, params, url = await self.open_panel()
        async with self.http_client.post(CONNECT, data={"ticket": params["ticket"]},
                                         headers=self.same, allow_redirects=False) as response:
            self.assertEqual(response.status, 403)
        self.is_admin = False
        async with self.http_client.get(url) as response:
            self.assertEqual(response.status, 401)
        self.is_admin = True
        self.bridge.revoke(lease)
        async with self.http_client.get(url) as response:
            self.assertEqual(response.status, 401)

    async def test_session_and_sanitized_responses(self):
        lease, params, url = await self.open_panel()
        async with self.http_client.get(url) as response:
            self.assertTrue(str(response.url).endswith(url + "login.html"))
            csp = response.headers["Content-Security-Policy"]
            self.assertEqual(csp.count("frame-ancestors 'self'"), 2)
            self.assertNotIn("frame-ancestors 'none'", csp)
            self.assertIn("style-src 'self'", csp)
        async with self.http_client.post(url + "login.html", data={"password": "fixture"},
                                         headers={"Origin": "https://other.invalid"}, allow_redirects=False) as response:
            self.assertEqual(response.status, 403)
        async with self.http_client.post(url + "login.html", data={"password": "fixture"},
                                         headers=self.same, allow_redirects=False) as response:
            self.assertEqual(response.status, 303)
            token = response.cookies.get(UPSTREAM_COOKIE)
            self.assertIsNotNone(token)
            self.assertEqual(token["path"], url.rstrip("/").rsplit("/", 1)[0] + "/")
            self.assertTrue(token["httponly"])
            self.assertNotIn("go2rtc_session", response.cookies)
            self.assertEqual(response.headers["Location"], url)
        # No HA runtime state is carried over. The same browser gets a new
        # authorized lease and presents its existing upstream cookie.
        self.bridge.revoke(lease)
        fresh = Bridge(self.http, self.upstream, self.bridge.is_admin)
        self.bridge.leases = fresh.leases
        self.bridge.tickets = fresh.tickets
        _, _, url2 = await self.open_panel(params["resume"], params["tab"])
        self.assertEqual(url2, url)
        async with self.http_client.get(url + "login.html", cookies={}) as response:
            self.assertEqual(response.status, 200)
        async with self.http_client.get(url2 + "login.html") as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.last_cookie, "x" * 43)
        self.assertEqual(self.last_original, self.upstream.removesuffix("/rtc"))
        async with self.http_client.get(url2 + "external.html", allow_redirects=False) as response:
            self.assertEqual(response.status, 502)
        _, _, url3 = await self.open_panel()
        async with self.http_client.get(url3 + "login.html") as response:
            self.assertEqual(response.status, 200)
        self.assertIsNone(self.last_cookie)
        # A second tab shares the upstream session, not the HA lease.
        tablease, _, other_tab = await self.open_panel(params["resume"])
        self.assertNotEqual(other_tab, url2)
        async with self.http_client.get(other_tab + "login.html") as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.last_cookie, "x" * 43)
        self.bridge.revoke(tablease)
        # Separate panel paths stay authorized when the additional tab closes.
        async with self.http_client.get(url2 + "login.html") as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.last_cookie, "x" * 43)
        async with self.http_client.post(url2 + "api/auth/logout", headers=self.same,
                                         allow_redirects=False) as response:
            self.assertEqual(response.status, 303)
            self.assertEqual(response.cookies[UPSTREAM_COOKIE]["max-age"], "0")
        async with self.http_client.get(url2 + "login.html") as response:
            self.assertEqual(response.status, 200)
        self.assertIsNone(self.last_cookie)

    async def test_websocket_binary(self):
        _, _, url = await self.open_panel()
        async with self.http_client.ws_connect(url + "api/ws", headers=self.same) as ws:
            await ws.send_bytes(b"fixture video")
            self.assertEqual(await ws.receive_bytes(timeout=3), b"fixture video")
