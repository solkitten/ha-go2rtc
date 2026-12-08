"""Native Home Assistant admin panel for external go2rtc-hksv."""
from __future__ import annotations

from pathlib import Path

from aiohttp import ClientSession, DummyCookieJar
import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from aiohttp import web
from homeassistant.const import CONF_URL

from .proxy import Bridge, CONNECT, VIEW

DOMAIN = "go2rtc_panel"
PANEL = "go2rtc-admin"
MODULE = "/go2rtc-panel-assets/panel.js"
async def async_setup(hass, config):
    await hass.http.async_register_static_paths([
        StaticPathConfig(MODULE, str(Path(__file__).with_name("panel.js")), False)
    ])
    hass.http.register_view(ConnectView(hass))
    hass.http.register_view(ProxyView(hass))
    websocket_api.async_register_command(hass, ws_connect)
    return True


async def async_setup_entry(hass, entry):
    session = ClientSession(cookie_jar=DummyCookieJar())

    async def is_admin(user_id):
        user = await hass.auth.async_get_user(user_id)
        return bool(user and user.is_active and user.is_admin)

    bridge = Bridge(session, entry.data[CONF_URL], is_admin, namespace=entry.entry_id)
    try:
        await panel_custom.async_register_panel(
            hass, frontend_url_path=PANEL, webcomponent_name="go2rtc-admin-panel",
            sidebar_title="go2rtc", sidebar_icon="mdi:cctv", module_url=f"{MODULE}?v=0.3.0",
            require_admin=True, embed_iframe=False,
        )
    except Exception:
        await session.close()
        raise
    hass.data[DOMAIN] = bridge
    return True


async def async_unload_entry(hass, entry):
    frontend.async_remove_panel(hass, PANEL)
    bridge = hass.data.pop(DOMAIN)
    for key in list(bridge.leases):
        bridge.revoke(key)
    await bridge.http.close()
    return True


class RoutedView(HomeAssistantView):
    # The iframe cannot attach HA's bearer header. A one-use WS ticket and
    # a path-scoped HttpOnly lease bind HTTP access to a live HA admin session.
    requires_auth = False

    def __init__(self, hass):
        self.hass = hass

    def get_bridge(self):
        bridge = self.hass.data.get(DOMAIN)
        if bridge is None:
            raise web.HTTPNotFound()
        return bridge


class ConnectView(RoutedView):
    name = "api:go2rtc_panel:connect"
    url = CONNECT

    async def post(self, request):
        return await self.get_bridge().connect(request)


class ProxyView(RoutedView):
    name = "api:go2rtc_panel:proxy"
    url = VIEW + "{browser}/{pane}/{tail:.*}"

    async def get(self, request, **kwargs):
        return await self.get_bridge().proxy(request)

    head = get
    post = get
    put = get
    patch = get
    delete = get


@websocket_api.websocket_command({
    vol.Required("type"): "go2rtc_panel/connect",
    vol.Optional("resume"): vol.All(str, vol.Length(max=64)),
    vol.Optional("tab"): vol.All(str, vol.Length(max=64)),
})
@websocket_api.async_response
async def ws_connect(hass, connection, msg):
    """Start an iframe lease tied to this authenticated subscription."""
    user = connection.user
    msg_id = msg["id"]
    if not user or not user.is_active or not user.is_admin:
        connection.send_error(msg_id, "unauthorized", "Home Assistant administrator required.")
        return
    bridge = hass.data.get(DOMAIN)
    if bridge is None:
        connection.send_error(msg_id, "not_configured", "go2rtc is not configured.")
        return
    # At most one active iframe subscription per connection.
    for k, cleanup in list(connection.subscriptions.items()):
        if getattr(cleanup, "_go2rtc_panel", False):
            connection.subscriptions.pop(k, None)
            cleanup()
    key, credentials = bridge.lease(user.id, msg.get("resume"), msg.get("tab"))

    def close():
        bridge.revoke(key)

    close._go2rtc_panel = True
    connection.subscriptions[msg_id] = close
    connection.send_result(msg_id)
    connection.send_event(msg_id, credentials)
