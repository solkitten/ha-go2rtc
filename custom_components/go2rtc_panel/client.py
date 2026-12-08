"""A small, fixed-function client; no browser traffic is proxied."""
from __future__ import annotations

import asyncio
import base64
import json
import re
from yarl import URL
import aiohttp

MAX_CONFIG = 4 * 1024 * 1024
COOKIE = "go2rtc_session"
BASE = re.compile(r"(?:/[a-zA-Z0-9_-]+)*")


class Go2RTCError(Exception):
    """Safe error to display to a Home Assistant administrator."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def normalize_url(value: str) -> str:
    """Accept an origin, or an origin followed by a simple go2rtc base path."""
    value = value.strip()
    if "://" not in value:
        value = "http://" + value
    url = URL(value)
    try:
        valid = (
            url.scheme in {"http", "https"} and url.host and url.port is not None
            and 1 <= url.port <= 65535 and url.user is None and url.password is None
            and not url.query_string and not url.fragment and "?" not in value and "#" not in value
            and not any(ord(ch) < 33 for ch in value)
            and BASE.fullmatch(url.path.rstrip("/"))
        )
    except (ValueError, UnicodeError) as err:
        raise ValueError("Invalid address") from err
    if not valid:
        raise ValueError("Invalid address")
    return str(url.with_path(url.path.rstrip("/"))).rstrip("/")


class Client:
    def __init__(self, session, url, cookie=None):
        self.session = session
        self.url = url
        self.origin = str(URL(url).origin())
        self.cookie = cookie

    async def _request(self, method, path, *, ok=(200,), params=None,
                       data=None, etag=None, limit=1024 * 1024,
                       config_error=False):
        headers = {"Accept": "application/json", "Origin": self.origin}
        if self.cookie:
            headers["Cookie"] = f"{COOKIE}={self.cookie}"
        if etag:
            headers["If-Match"] = etag
        try:
            async with self.session.request(
                method, self.url + path, params=params, data=data, headers=headers,
                allow_redirects=False, timeout=aiohttp.ClientTimeout(total=18),
            ) as rsp:
                if rsp.status in {401, 403}:
                    raise Go2RTCError("go2rtc_login", "Sign in to go2rtc.")
                if rsp.status == 412:
                    raise Go2RTCError("config_conflict", "Config changed on the server. Reload before saving.")
                if rsp.status == 429:
                    raise Go2RTCError("rate_limit", "Too many sign-in attempts. Try again in a minute.")
                if rsp.status == 400 and config_error:
                    detail = (await rsp.content.read(4096)).decode("utf-8", "replace")
                    raise Go2RTCError("invalid_config", detail.strip() or "Invalid YAML.")
                if rsp.status not in ok:
                    raise Go2RTCError("go2rtc_http", f"go2rtc returned HTTP {rsp.status}.")
                chunks = bytearray()
                if limit:
                    async for chunk in rsp.content.iter_chunked(16384):
                        chunks.extend(chunk)
                        if len(chunks) > limit:
                            raise Go2RTCError("result_too_large", "Response exceeds the panel limit.")
                return rsp.headers, rsp.cookies, bytes(chunks)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise Go2RTCError("go2rtc_unavailable", "Home Assistant could not reach go2rtc.") from err

    async def _json(self, path):
        _, _, raw = await self._request("GET", path)
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError) as err:
            raise Go2RTCError("bad_response", "The server did not return valid go2rtc data.") from err
        if not isinstance(value, dict):
            raise Go2RTCError("bad_response", "Unexpected go2rtc response.")
        return value

    async def status(self):
        value = await self._json("/api/auth/session")
        if type(value.get("enabled")) is not bool or type(value.get("authenticated")) is not bool:
            raise Go2RTCError("bad_response", "This server does not support go2rtc-hksv sessions.")
        return value

    async def login(self, username, password):
        _, cookies, _ = await self._request(
            "POST", "/login.html", ok=(303,), limit=0,
            data={"username": username, "password": password},
        )
        cookie = cookies.get(COOKIE)
        if not cookie or not re.fullmatch(r"[a-zA-Z0-9_=-]{16,256}", cookie.value):
            raise Go2RTCError("bad_response", "go2rtc did not create a login session.")
        self.cookie = cookie.value
        if not (await self.status())["authenticated"]:
            raise Go2RTCError("go2rtc_login", "go2rtc did not accept the login session.")
        return self.cookie

    async def logout(self):
        await self._request("POST", "/api/auth/logout", ok=(303,), limit=0)

    async def get_config(self):
        headers, _, raw = await self._request("GET", "/api/config", limit=MAX_CONFIG)
        etag = headers.get("ETag")
        if not etag:
            raise Go2RTCError("bad_response", "This go2rtc server does not support safe config editing.")
        return {"yaml": raw.decode("utf-8", "replace"), "etag": etag}

    async def write_config(self, value, *, etag=None, validate=False):
        raw = value.encode("utf-8")
        if len(raw) > MAX_CONFIG:
            raise Go2RTCError("invalid_config", "Config exceeds 4 MiB.")
        headers, _, _ = await self._request("POST", "/api/config", ok=(204,) if validate else (200,),
                                            params={"validate": 1} if validate else None,
                                            data=raw, etag=etag, limit=0, config_error=True)
        return {"etag": headers.get("ETag")}

    async def restart(self):
        await self._request("POST", "/api/restart", limit=0)

    async def streams(self):
        data = await self._json("/api/streams")
        return [{"name": name, "viewers": len(stream.get("consumers") or [])}
                for name, stream in sorted(data.items()) if isinstance(stream, dict)]

    async def preview(self, name):
        if name not in {stream["name"] for stream in await self.streams()}:
            raise Go2RTCError("bad_stream", "Stream not found.")
        headers, _, raw = await self._request(
            "GET", "/api/frame.jpeg", params={"src": name, "width": 320, "height": 180,
                                            "cache": "5s", "timeout": "12s"}, limit=524288,
        )
        if headers.get("Content-Type", "").split(";")[0] != "image/jpeg" or not raw.startswith(b"\xff\xd8"):
            raise Go2RTCError("bad_response", "go2rtc did not return a JPEG frame.")
        return {"jpeg": base64.b64encode(raw).decode("ascii")}

    async def logs(self):
        _, _, raw = await self._request("GET", "/api/log")
        return {"log": "\n".join(raw.decode("utf-8", "replace").splitlines()[-300:])}
