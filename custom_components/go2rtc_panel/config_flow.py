"""Set up an external go2rtc-hksv server."""
from aiohttp import ClientSession, DummyCookieJar
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_URL

from .client import Client, Go2RTCError, normalize_url

DOMAIN = "go2rtc_panel"


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Connect to a single admin server."""
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
            except ValueError:
                errors["base"] = "invalid_url"
            else:
                try:
                    async with ClientSession(cookie_jar=DummyCookieJar()) as session:
                        await Client(session, url).status()
                except Go2RTCError:
                    errors["base"] = "cannot_connect"
                else:
                    await self.async_set_unique_id(DOMAIN)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title="go2rtc", data={CONF_URL: url})
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=vol.Schema({vol.Required(CONF_URL, default="http://"): str}),
        )
