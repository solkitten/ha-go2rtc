# go2rtc Admin for Home Assistant

Open the original web interface of a separate go2rtc-hksv server from the Home Assistant sidebar. Home Assistant proxies the requests; the browser never connects directly to the go2rtc LAN address. No go2rtc port forward or separate public domain is needed.

> [!IMPORTANT]
> This integration is designed and tested for the custom UI build of `go2rtc-hksv`. Persistent sign-in requires a build that includes the server-side session store, with session authentication enabled. Stock go2rtc and other builds without that store may still display the UI, but the integration cannot keep you signed in across go2rtc restarts on those builds.

## Install from Home Assistant Marketplace

1. Open **Settings → Marketplace → Add from link**. Connect GitHub if prompted.
2. Add `https://github.com/solkitten/ha-go2rtc` as an integration and install **go2rtc Admin**.
3. Restart Home Assistant, then add **go2rtc Admin** in **Settings → Devices & services**.
4. Enter the go2rtc Web UI URL with its port, for example `http://192.0.2.10:1984`. Include the base path if the server uses one.

See the [Marketplace custom repository guide](https://www.home-assistant.io/integrations/marketplace/#custom-repositories). For a manual install, copy `custom_components/go2rtc_panel` into `/config/custom_components/` and continue from step 3.

## Use

Open **go2rtc** in the sidebar. If go2rtc has its own authentication enabled, sign in with your existing go2rtc credentials. The password is not stored in Home Assistant configuration. The panel uses a path-scoped HttpOnly browser cookie and a separate, live administrator lease from HA. It stores neither a password nor a go2rtc cookie in HA itself. Reloading the tab or restarting HA reuses a valid session. On the supported `go2rtc-hksv` build, the session also survives go2rtc restarts and is valid for up to seven days from sign-in. Signing out, expiration, or changing the go2rtc credentials ends the session.

The panel loads the same pages and styles as direct access, including **Streams**, **Config**, and **Log**. HTTP requests and the player WebSocket go through Home Assistant. Direct-media paths such as RTSP, direct WebRTC connectivity, microphone permissions, and third-party vendor login redirects are not made remotely accessible by the proxy. The administration path does not require the browser to reach the camera network.

Only HA administrators may obtain a panel session. The embedded interface runs on the Home Assistant origin, so point the integration only at a go2rtc-hksv instance you administer and trust. Use HTTPS with a trusted certificate or an isolated LAN for HA-to-go2rtc HTTP.

## Remove

Delete the integration in **Devices & services** to remove the sidebar item and close the proxy. This does not change the go2rtc server.

## Tests

`python -m pip install -r requirements-test.txt`, then `python -m unittest discover -s tests -v`.
With Playwright, Edge, and a local go2rtc-hksv executable, set `GO2RTC_TEST_EXE` and run `python tests/run_proxy_browser.py` from the repository root with `PYTHONPATH=.` set. Browser tests use an HA stand-in and the actual go2rtc UI; they do not contact your cameras.
