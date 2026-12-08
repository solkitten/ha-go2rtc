import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest

from aiohttp import ClientSession, DummyCookieJar, web


def module(name, **values):
    mod = ModuleType(name)
    mod.__dict__.update(values)
    sys.modules[name] = mod
    return mod


# Stand-ins for the HA wiring only; use real HTTP for all go2rtc checks.
def identity(fn):
    return fn


ws = SimpleNamespace(websocket_command=lambda schema: identity, async_response=identity,
                     async_register_command=lambda *args: None)
module("homeassistant")
module("homeassistant.components",
       frontend=SimpleNamespace(async_remove_panel=lambda *args: None),
       panel_custom=SimpleNamespace(), websocket_api=ws)
module("homeassistant.components.http", StaticPathConfig=SimpleNamespace)
module("homeassistant.const", CONF_URL="url")

from custom_components.go2rtc_panel import DOMAIN, State, ws_admin
from custom_components.go2rtc_panel.client import Client, Go2RTCError, normalize_url

OLD = '"'+ 'a' * 64 + '"'
NEW = '"'+ 'b' * 64 + '"'


class Connection:
    def __init__(self, user="admin", role=True, active=True):
        self.user = SimpleNamespace(id=user, is_admin=role, is_active=active)
        self.result = None
        self.error = None

    def send_result(self, _, result):
        self.result = result

    def send_error(self, _, code, text):
        self.error = code


class TestPanel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.yaml = b"streams: {}\n"
        self.etag = OLD
        self.cookie = "x" * 24
        self.restarts = 0
        self.requests = 0
        async def handler(r):
            self.requests += 1
            if r.path == "/api/auth/session":
                return web.json_response({"enabled": True, "authenticated": r.cookies.get("go2rtc_session") == self.cookie})
            if r.path == "/login.html":
                creds = await r.post()
                if creds.get("password") != "fixture":
                    return web.Response(status=401)
                if r.headers.get("Origin") != f"http://{r.host}":
                    return web.Response(status=403)
                res = web.HTTPSeeOther("/")
                res.set_cookie("go2rtc_session", self.cookie, httponly=True)
                return res
            if r.cookies.get("go2rtc_session") != self.cookie:
                return web.Response(status=401)
            if r.path == "/api/auth/logout":
                return web.HTTPSeeOther("/login.html")
            if r.path == "/api/streams":
                return web.json_response({"demo": {"consumers": [], "source": "do-not-export"}})
            if r.path == "/api/frame.jpeg":
                return web.Response(body=b"\xff\xd8ok", content_type="image/jpeg")
            if r.path == "/api/log":
                return web.Response(text='{"message":"test"}\n')
            if r.path == "/api/restart":
                self.restarts += 1
                return web.Response()
            if r.path == "/api/config":
                if r.method == "GET":
                    return web.Response(body=self.yaml, headers={"ETag": self.etag})
                data = await r.read()
                if b"invalid" in data:
                    return web.Response(status=400, text="invalid YAML")
                if r.query.get("validate"):
                    return web.Response(status=204)
                if r.headers.get("If-Match") != self.etag:
                    return web.Response(status=412)
                self.yaml = data
                self.etag = NEW
                return web.Response(headers={"ETag": NEW})
            return web.Response(status=404)
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        server = web.TCPSite(runner, "127.0.0.1", 0)
        await server.start()
        self.aio = ClientSession(cookie_jar=DummyCookieJar())
        self.addAsyncCleanup(self.aio.close)
        self.state = State(f"http://127.0.0.1:{runner.addresses[0][1]}", self.aio)
        self.hass = SimpleNamespace(data={DOMAIN: self.state})

    async def operation(self, op, conn=None, **extra):
        c = conn or Connection()
        await ws_admin(self.hass, c, {"id": 1, "operation": op, **extra})
        return c

    async def token(self):
        c = await self.operation("login", username="admin", password="fixture")
        return c.result["session"]

    async def test_roles_and_session_isolation(self):
        c = await self.operation("config_get", Connection(role=False))
        self.assertEqual(c.error, "unauthorized")
        c = await self.operation("config_get", Connection(active=False))
        self.assertEqual(c.error, "unauthorized")
        self.assertEqual(self.requests, 0)
        token = await self.token()
        c = await self.operation("config_get", Connection(user="other"), session=token)
        self.assertEqual(c.error, "go2rtc_login")
        c = await self.operation("logout", session=token)
        self.assertIsNone(c.error)
        c = await self.operation("config_get", session=token)
        self.assertEqual(c.error, "go2rtc_login")

    async def test_admin_flow(self):
        token = await self.token()
        c = await self.operation("streams", session=token)
        self.assertEqual(c.result, [{"name": "demo", "viewers": 0}])
        self.assertTrue((await self.operation("preview", session=token, name="demo")).result["jpeg"])
        self.assertEqual((await self.operation("preview", session=token, name="url:other")).error, "bad_stream")
        self.assertIn("test", (await self.operation("logs", session=token)).result["log"])
        c = await self.operation("config_get", session=token)
        self.assertEqual(c.result["etag"], OLD)
        self.assertEqual((await self.operation("config_check", session=token, yaml="invalid")).error, "invalid_config")
        self.assertIsNone((await self.operation("config_check", session=token, yaml="streams: {}")).error)
        self.assertEqual(self.yaml, b"streams: {}\n")
        c = await self.operation("config_save", session=token, yaml="streams: {}\n# new", etag=OLD)
        self.assertEqual(c.result["etag"], NEW)
        self.assertEqual((await self.operation("config_save", session=token, yaml="bad", etag=OLD)).error, "config_conflict")
        self.assertEqual(self.restarts, 0)
        self.assertIsNone((await self.operation("restart", session=token)).error)
        self.assertEqual(self.restarts, 1)


class TestURL(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(normalize_url("192.0.2.1:1984"), "http://192.0.2.1:1984")
        self.assertEqual(normalize_url("https://[::1]:1984/rtc/"), "https://[::1]:1984/rtc")
        for value in ("file:///x", "http://user:pass@local", "http://local/?", "http://local/#", "http://local:99999", "http://local:bad"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_url(value)


@unittest.skipUnless(os.environ.get("GO2RTC_TEST_EXE"), "GO2RTC_TEST_EXE not set")
class TestActualGo2RTC(unittest.IsolatedAsyncioTestCase):
    async def test_session_and_config(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "go2rtc.yaml"
            config.write_text(f'''
app:
  modules: [api, streams]
api:
  listen: "127.0.0.1:{port}"
  base_path: /rtc
  username: fixture
  password: fixture-pass
streams:
  fixture: rtsp://127.0.0.1:9/nonexistent
''')
            process = subprocess.Popen([os.environ["GO2RTC_TEST_EXE"], "-config", str(config)],
                                       cwd=d, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                async with ClientSession(cookie_jar=DummyCookieJar()) as session:
                    client = Client(session, normalize_url(f"127.0.0.1:{port}/rtc/"))
                    for _ in range(50):
                        try:
                            self.assertTrue((await client.status())["enabled"])
                            break
                        except Go2RTCError:
                            await asyncio.sleep(.1)
                    else:
                        self.fail("go2rtc did not start")
                    with self.assertRaises(Go2RTCError):
                        await client.get_config()
                    await client.login("fixture", "fixture-pass")
                    self.assertTrue((await client.status())["authenticated"])
                    self.assertEqual((await client.streams())[0]["name"], "fixture")
                    original = await client.get_config()
                    changed = original["yaml"] + "# changed by test\n"
                    await client.write_config(changed, validate=True)
                    self.assertEqual((await client.get_config())["yaml"], original["yaml"])
                    saved = await client.write_config(changed, etag=original["etag"])
                    self.assertEqual((await client.get_config())["etag"], saved["etag"])
                    with self.assertRaises(Go2RTCError) as err:
                        await client.write_config(changed, etag=original["etag"])
                    self.assertEqual(err.exception.code, "config_conflict")
                    await client.logout()
                    self.assertFalse((await client.status())["authenticated"])
            finally:
                process.terminate()
                process.wait(timeout=10)
