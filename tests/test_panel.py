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
module("homeassistant.components.http", StaticPathConfig=SimpleNamespace, HomeAssistantView=object)
module("homeassistant.const", CONF_URL="url")

from custom_components.go2rtc_panel import DOMAIN, ws_connect
from custom_components.go2rtc_panel.client import Client, Go2RTCError, normalize_url

class TestRole(unittest.IsolatedAsyncioTestCase):
    async def test_only_admins_get_proxy_tickets(self):
        for active, admin in [(False, True), (True, False)]:
            errors = []
            conn = SimpleNamespace(
                user=SimpleNamespace(is_active=active, is_admin=admin),
                send_error=lambda ident, code, message: errors.append(code),
            )
            # No hass.data exists; a denied user must not reach it.
            await ws_connect(None, conn, {"id": 1})
            self.assertEqual(errors, ["unauthorized"])

    async def test_ws_subscription_drops_lease(self):
        from custom_components.go2rtc_panel.proxy import Bridge
        async def admin(_):
            return True
        bridge = Bridge(None, "http://127.0.0.1:1984", admin)
        hass = SimpleNamespace(data={DOMAIN: bridge})
        events = []
        conn = SimpleNamespace(
            user=SimpleNamespace(id="fixture_admin", is_active=True, is_admin=True),
            subscriptions={},
            send_result=lambda ident: None,
            send_event=lambda ident, event: events.append(event),
        )
        await ws_connect(hass, conn, {"id": 1})
        self.assertIn(events[0]["ticket"], bridge.tickets)
        conn.subscriptions.pop(1)()
        self.assertNotIn(events[0]["ticket"], bridge.tickets)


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
