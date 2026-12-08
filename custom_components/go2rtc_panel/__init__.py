"""Native Home Assistant admin panel for external go2rtc-hksv."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import secrets
import time

from aiohttp import ClientSession, DummyCookieJar
import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import CONF_URL

from .client import Client, Go2RTCError, MAX_CONFIG

DOMAIN = "go2rtc_panel"
PANEL = "go2rtc-admin"
MODULE = "/go2rtc-panel-assets/panel.js"
TTL = 12 * 60 * 60
MAX_SESSIONS = 128
ETAG = re.compile(r'"[0-9a-f]{64}"')


@dataclass
class Session:
    user: str
    upstream_cookie: str
    expires: float


@dataclass
class State:
    url: str
    client_session: ClientSession
    sessions: dict[str, Session] = field(default_factory=dict)

    def expire(self):
        now = time.monotonic()
        for token, session in list(self.sessions.items()):
            if session.expires <= now:
                self.sessions.pop(token, None)


async def async_setup(hass, config):
    await hass.http.async_register_static_paths([
        StaticPathConfig(MODULE, str(Path(__file__).with_name("panel.js")), False)
    ])
    websocket_api.async_register_command(hass, ws_admin)
    return True


async def async_setup_entry(hass, entry):
    state = State(entry.data[CONF_URL], ClientSession(cookie_jar=DummyCookieJar()))
    try:
        await panel_custom.async_register_panel(
            hass, frontend_url_path=PANEL, webcomponent_name="go2rtc-admin-panel",
            sidebar_title="go2rtc", sidebar_icon="mdi:cctv", module_url=f"{MODULE}?v=0.1.1",
            require_admin=True, embed_iframe=False,
        )
    except Exception:
        await state.client_session.close()
        raise
    hass.data[DOMAIN] = state
    return True


async def async_unload_entry(hass, entry):
    frontend.async_remove_panel(hass, PANEL)
    state = hass.data.pop(DOMAIN)
    state.sessions.clear()
    await state.client_session.close()
    return True


@websocket_api.websocket_command({
    vol.Required("type"): "go2rtc_panel/admin",
    vol.Required("operation"): vol.In(
        ("status", "login", "logout", "streams", "preview", "config_get",
         "config_check", "config_save", "restart", "logs")
    ),
    vol.Optional("session"): vol.All(str, vol.Length(max=128)),
    vol.Optional("username"): vol.All(str, vol.Length(max=256)),
    vol.Optional("password"): vol.All(str, vol.Length(max=1024)),
    vol.Optional("name"): vol.All(str, vol.Length(min=1, max=512)),
    vol.Optional("yaml"): vol.All(str, vol.Length(max=MAX_CONFIG)),
    vol.Optional("etag"): vol.All(str, vol.Length(max=80)),
})
@websocket_api.async_response
async def ws_admin(hass, connection, msg):
    """Check permissions on every command, not just sidebar visibility."""
    user = connection.user
    msg_id = msg["id"]
    if user is None or not user.is_active or not user.is_admin:
        connection.send_error(msg_id, "unauthorized", "Home Assistant administrator required.")
        return
    state = hass.data.get(DOMAIN)
    if state is None:
        connection.send_error(msg_id, "not_configured", "go2rtc is not configured.")
        return
    try:
        result = await run_admin(state, user.id, msg)
    except Go2RTCError as err:
        connection.send_error(msg_id, err.code, str(err))
    else:
        connection.send_result(msg_id, result)


async def run_admin(state: State, user: str, msg: dict):
    state.expire()
    token = msg.get("session")
    entry = state.sessions.get(token) if token else None
    if entry and entry.user != user:
        entry = None
    api = Client(state.client_session, state.url, entry.upstream_cookie if entry else None)
    op = msg["operation"]
    if op == "status":
        return await api.status()
    if op == "login":
        if not msg.get("username") or not msg.get("password"):
            raise Go2RTCError("go2rtc_login", "Enter a go2rtc username and password.")
        cookie = await api.login(msg["username"], msg["password"])
        if entry:
            state.sessions.pop(token, None)
        while len(state.sessions) >= MAX_SESSIONS:
            state.sessions.pop(next(iter(state.sessions)))
        key = secrets.token_urlsafe(32)
        state.sessions[key] = Session(user, cookie, time.monotonic() + TTL)
        return {"session": key}
    if op == "logout":
        if entry:
            state.sessions.pop(token, None)
            await api.logout()
        return {}
    if not entry and (await api.status())["enabled"]:
        raise Go2RTCError("go2rtc_login", "Sign in to go2rtc.")
    if op == "config_get":
        return await api.get_config()
    if op == "config_check":
        if "yaml" not in msg:
            raise Go2RTCError("invalid_config", "No YAML supplied.")
        return await api.write_config(msg["yaml"], validate=True)
    if op == "config_save":
        if "yaml" not in msg or not ETAG.fullmatch(msg.get("etag", "")):
            raise Go2RTCError("config_conflict", "Load config before saving.")
        return await api.write_config(msg["yaml"], etag=msg["etag"])
    if op == "restart":
        if entry:
            state.sessions.pop(token, None)
        await api.restart()
        return {}
    if op == "streams":
        return await api.streams()
    if op == "preview" and "name" in msg:
        return await api.preview(msg["name"])
    if op == "logs":
        return await api.logs()
    raise Go2RTCError("bad_request", "Unknown operation or missing parameters.")
