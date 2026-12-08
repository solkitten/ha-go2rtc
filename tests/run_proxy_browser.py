"""Run the actual go2rtc UI under a local dummy HA browser/connection."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile

from aiohttp import ClientSession, DummyCookieJar, web
from test_panel import Go2RTCError
from custom_components.go2rtc_panel.client import Client
from custom_components.go2rtc_panel.proxy import Bridge, CONNECT, VIEW

PANEL = (Path(__file__).resolve().parents[1] / "custom_components/go2rtc_panel/panel.js").read_text(encoding="utf-8")
DOCUMENT = """
<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{margin:0}#ha-header{height:48px}</style>
<div id="ha-header"></div><div id="auto-height-ha-panel"><go2rtc-admin-panel></go2rtc-admin-panel></div>
<script type="module">
import "/panel.js";
document.querySelector("go2rtc-admin-panel").hass = {
  user:{id:"fixture-admin"},
  connection: {subscribeMessage: async (cb, msg) => {
    const r = await fetch('/fixture-ticket', {method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(msg)});
    if (!r.ok) throw new Error("Could not mint fixture ticket");
    cb(await r.json());
    return () => {};
  }},
};
</script>
"""


async def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "go2rtc.yaml"
        path.write_text(f"""
app:
  modules: [api, streams]
api:
  listen: "127.0.0.1:{port}"
  base_path: /rtc
  username: fixture
  password: fixture-pass
streams:
  camera-demo: rtsp://127.0.0.1:9/nonexistent
""")
        def start_go():
            return subprocess.Popen([os.environ["GO2RTC_TEST_EXE"], "-config", str(path)], cwd=d,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        go = start_go()
        try:
            async with ClientSession(cookie_jar=DummyCookieJar()) as session:
                url = f"http://127.0.0.1:{port}/rtc"
                async def ready():
                    for _ in range(50):
                        try:
                            if (await Client(session, url).status())["enabled"]:
                                break
                        except Go2RTCError:
                            await asyncio.sleep(.1)
                    else:
                        raise RuntimeError("Test go2rtc did not start")
                await ready()

                async def is_admin(uid):
                    return uid == "fixture-admin"

                def new_bridge():
                    return Bridge(session, url, is_admin, namespace="test-entry")

                bridge = new_bridge()
                app = web.Application()
                app.router.add_get("/", lambda_req_doc)
                app.router.add_get("/panel.js", lambda_req_js)
                async def connect(req):
                    return await bridge.connect(req)

                async def proxy(req):
                    return await bridge.proxy(req)

                async def restart(req):
                    nonlocal bridge, go
                    for lease in list(bridge.leases):
                        bridge.revoke(lease)
                    bridge = new_bridge()
                    go.terminate()
                    go.wait(timeout=10)
                    go = start_go()
                    await ready()
                    return web.Response(status=204)

                app.router.add_post("/fixture-restart", restart)
                app.router.add_post(CONNECT, connect)
                app.router.add_route("*", VIEW + "{browser}/{pane}/{tail:.*}", proxy)

                async def ticket(req):
                    data = await req.json()
                    _, payload = bridge.lease("fixture-admin", data.get("resume"), data.get("tab"))
                    return web.json_response(payload)

                app.router.add_post("/fixture-ticket", ticket)
                runner = web.AppRunner(app)
                await runner.setup()
                try:
                    site = web.TCPSite(runner, "127.0.0.1", 0)
                    await site.start()
                    addr = f"http://127.0.0.1:{runner.addresses[0][1]}/"
                    result = await asyncio.create_subprocess_exec(
                        "node.exe" if os.name == "nt" else "node",
                        str(Path(__file__).with_name("panel-smoke.cjs")),
                        env=dict(os.environ, HA_PROXY_TEST_URL=addr))
                    if await asyncio.wait_for(result.wait(), 65) != 0:
                        raise RuntimeError("Browser test failed")
                finally:
                    await runner.cleanup()
                if "# saved through HA proxy" not in path.read_text():
                    raise RuntimeError("The test config was not updated")
        finally:
            go.terminate()
            go.wait(timeout=10)


async def lambda_req_doc(req):
    return web.Response(text=DOCUMENT, content_type="text/html")


async def lambda_req_js(req):
    return web.Response(text=PANEL, content_type="text/javascript")


asyncio.run(main())
