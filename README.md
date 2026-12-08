# go2rtc Admin for Home Assistant

A native Home Assistant sidebar panel for a separate go2rtc-hksv server. No iframe, direct browser access to the go2rtc port, or separate public domain is needed. The Home Assistant backend makes the requests to the configured instance.

## Install from Home Assistant Marketplace

1. Open **Settings → Marketplace → Add from link**. Connect GitHub if prompted.
2. Add `https://github.com/solkitten/ha-go2rtc` as an integration and install **go2rtc Admin**.
3. Restart Home Assistant, then add **go2rtc Admin** in **Settings → Devices & services**. The integration only asks for the go2rtc URL.

See the [Marketplace custom repository guide](https://www.home-assistant.io/integrations/marketplace/#custom-repositories).

## Install manually

1. Copy `custom_components/go2rtc_panel` into `/config/custom_components/` on Home Assistant. Do not copy the repository root over `/config`.
2. Restart Home Assistant. Open **Settings → Devices & services → Add integration → go2rtc Admin**.
3. Enter the go2rtc address with port, e.g. `http://192.0.2.10:1984`. Enter a base path too if the server is configured with one.
4. Open **go2rtc** in the sidebar. If the server requires sign-in, enter its existing credentials in the panel. This step does not add another configuration field.

The target must be a trusted go2rtc-hksv build with the session and config editor APIs. Home Assistant must be able to reach it. HTTPS certificates are verified; use a trusted certificate or an isolated LAN for HTTP.

## What the panel does

- **Streams:** names, active connections, on-demand JPEG preview (no background polling).
- **Config:** edit YAML, validate it on the server, save with version checks, or save and request a restart. Editing stream definitions takes place here. Saving is blocked if another editor changed the file.
- **Logs:** read recent go2rtc logs.

Only Home Assistant administrators can see the sidebar item and call its backend commands. The integration stores the address, not the go2rtc password. Upstream login sessions are kept in server memory and tied to the HA user; reloading the browser may require signing in again. A separate go2rtc browser login is unaffected.

The same commands go through Home Assistant when it is accessed remotely (including Home Assistant Cloud); there is no need to forward the go2rtc port. The panel does not include continuous live video, WebRTC or talkback. This is not a proxy for the original web pages or the full go2rtc API.

## Remove

Delete the integration in **Devices & services** to remove the sidebar item and close its connection. This does not change the go2rtc server.

## Tests

`python -m pip install -r requirements-test.txt`, then `python -m unittest discover -s tests -v`. The tests use lightweight HA stand-ins and an HTTP fixture; they do not contact your cameras. Optionally point `GO2RTC_TEST_EXE` to a local go2rtc-hksv binary to add the real-server checks.
