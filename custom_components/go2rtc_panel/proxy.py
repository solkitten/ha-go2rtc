"""Authenticated, fixed-target HTTP and WebSocket bridge for the go2rtc UI."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import re
import secrets
import time

from aiohttp import ClientError, ClientTimeout, WSMsgType, web
from yarl import URL

from .client import COOKIE, MAX_CONFIG

ROOT = "/api/go2rtc_panel"
VIEW = ROOT + "/view/"
CONNECT = ROOT + "/connect"
BROWSER_COOKIE = "ha_go2rtc_panel"
UPSTREAM_COOKIE = "ha_go2rtc_upstream"
SESSION_AGE = 7 * 24 * 60 * 60
TICKET_AGE = 30
MAX_ACTIVE = 64
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,64}")
UPSTREAM_TOKEN = re.compile(r"[a-zA-Z0-9_-]{43}")
PATH = re.compile(r"(?:[a-zA-Z0-9_.-]+/)*[a-zA-Z0-9_.-]*")
RESPONSE_HEADERS = {"content-type", "etag", "last-modified", "content-range",
                    "accept-ranges", "retry-after", "x-content-type-options"}
REQUEST_HEADERS = {"accept", "content-type", "if-match", "if-none-match", "range"}
REDIRECTS = {301, 302, 303, 307, 308}
SAFE = {"GET", "HEAD"}
WEBSOCKET_LIMIT = 4 * 1024 * 1024


@dataclass
class Lease:
    user: str
    ticket: str
    browser: str
    pane: str
    expires: float
    origin: str | None = None


class Bridge:
    def __init__(self, http, url, is_admin, namespace=""):
        self.http = http
        self.url = URL(url)
        self.origin = str(self.url.origin())
        self.is_admin = is_admin
        self.namespace = namespace
        self.leases: dict[str, Lease] = {}
        self.tickets: dict[str, str] = {}

    def lease(self, user, resume=None, tab=None):
        now = time.monotonic()
        for key, lease in list(self.leases.items()):
            if lease.expires <= now:
                self.revoke(key)
        if not isinstance(resume, str) or not TOKEN.fullmatch(resume):
            resume = secrets.token_urlsafe(32)
        # A stable path lets the browser send the HttpOnly upstream cookie
        # after an HA restart, but it does not grant access without a new lease.
        scope = b"\0".join(part.encode() for part in (self.namespace, str(self.url), user, resume))
        browser = hashlib.sha256(scope).hexdigest()[:32]
        if not isinstance(tab, str) or not TOKEN.fullmatch(tab):
            tab = secrets.token_urlsafe(32)
        pane = hashlib.sha256(scope + b"\0" + tab.encode()).hexdigest()[:32]
        if len(self.leases) >= MAX_ACTIVE:
            self.revoke(next(iter(self.leases)))
        key, ticket = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.leases[key] = Lease(user, ticket, browser, pane, now + TICKET_AGE)
        self.tickets[ticket] = key
        return key, {"ticket": ticket, "resume": resume, "tab": tab}

    def revoke(self, key):
        lease = self.leases.pop(key, None)
        if lease:
            self.tickets.pop(lease.ticket, None)

    async def connect(self, req):
        origin = browser_origin(req)
        if origin is None or req.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            raise web.HTTPForbidden()
        if req.content_length is None or req.content_length > 512:
            raise web.HTTPBadRequest()
        data = await req.post()
        ticket = data.get("ticket", "")
        if not isinstance(ticket, str) or not TOKEN.fullmatch(ticket):
            raise web.HTTPForbidden()
        key = self.tickets.pop(ticket, None)
        lease = self.leases.get(key)
        if (not lease or lease.origin or lease.expires <= time.monotonic()
                or not await self.is_admin(lease.user) or self.leases.get(key) is not lease):
            raise web.HTTPForbidden()
        lease.origin = origin
        lease.expires = time.monotonic() + SESSION_AGE
        panel_path = VIEW + lease.browser + "/" + lease.pane + "/"
        response = web.HTTPSeeOther(panel_path)
        response.set_cookie(BROWSER_COOKIE, key, path=panel_path, max_age=SESSION_AGE, secure=origin.startswith("https:"),
                            httponly=True, samesite="Strict")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        raise response

    async def proxy(self, req):
        key = req.cookies.get(BROWSER_COOKIE, "")
        lease = self.leases.get(key) if TOKEN.fullmatch(key) else None
        if (not lease or not lease.origin or lease.expires <= time.monotonic()
                or req.match_info.get("browser") != lease.browser
                or req.match_info.get("pane") != lease.pane
                or not await self.is_admin(lease.user) or self.leases.get(key) is not lease):
            raise web.HTTPUnauthorized(text="Open go2rtc from the Home Assistant sidebar.")
        tail = req.match_info.get("tail", "")
        if not allowed(tail):
            raise web.HTTPNotFound()
        upgrade = req.headers.get("Upgrade", "").lower() == "websocket"
        if (upgrade or req.method not in SAFE) and not same_origin(req, lease.origin):
            raise web.HTTPForbidden()
        url = self.url.with_path(self.url.path.rstrip("/") + "/" + tail).with_query(req.query)
        headers = {k: v for k, v in req.headers.items() if k.lower() in REQUEST_HEADERS}
        headers["Origin"] = self.origin
        cookie_token = req.cookies.get(UPSTREAM_COOKIE, "")
        if UPSTREAM_TOKEN.fullmatch(cookie_token):
            headers["Cookie"] = f"{COOKIE}={cookie_token}"
        if upgrade:
            if tail != "api/ws" or req.method != "GET":
                raise web.HTTPNotFound()
            return await self.websocket(req, url, headers, lease, key)
        if req.method not in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}:
            raise web.HTTPMethodNotAllowed(req.method, ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
        data = bytearray()
        has_body = req.can_read_body
        if has_body:
            if req.content_length is not None and req.content_length > MAX_CONFIG:
                raise web.HTTPRequestEntityTooLarge(max_size=MAX_CONFIG, actual_size=req.content_length)
            async for chunk in req.content.iter_chunked(16384):
                data.extend(chunk)
                if len(data) > MAX_CONFIG:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_CONFIG, actual_size=len(data))
        try:
            async with self.http.request(
                req.method, url, data=bytes(data) if has_body else None,
                headers=headers, allow_redirects=False,
                timeout=ClientTimeout(total=None, connect=8, sock_read=30),
            ) as source:
                out = {k: v for k, v in source.headers.items() if k.lower() in RESPONSE_HEADERS}
                out["Cache-Control"] = "no-store"
                out["X-Content-Type-Options"] = "nosniff"
                out["Referrer-Policy"] = "same-origin"
                if source.status in REDIRECTS:
                    dest = proxied_location(self.url, url, source.headers.get("Location", ""),
                                             VIEW + lease.browser + "/" + lease.pane + "/")
                    if dest is None:
                        raise web.HTTPBadGateway(text="go2rtc returned a redirect outside this panel.")
                    out["Location"] = dest
                if source.content_type == "text/html":
                    out["Content-Security-Policy"] = frame_policy(
                        source.headers.getall("Content-Security-Policy", []))
                response = web.StreamResponse(status=source.status, headers=out)
                cookie = source.cookies.get(COOKIE)
                if cookie is not None and req.method == "POST" and source.status == 303:
                    cookie_path = VIEW + lease.browser + "/"
                    if tail == "api/auth/logout":
                        response.del_cookie(UPSTREAM_COOKIE, path=cookie_path)
                    elif tail == "login.html" and UPSTREAM_TOKEN.fullmatch(cookie.value):
                        age = cookie["max-age"]
                        max_age = min(SESSION_AGE, int(age, 10)) if re.fullmatch(r"[0-9]{1,9}", age) else SESSION_AGE
                        response.set_cookie(UPSTREAM_COOKIE, cookie.value, path=cookie_path,
                                            max_age=max_age, secure=lease.origin.startswith("https:"),
                                            httponly=True, samesite="Strict")
                await response.prepare(req)
                if req.method != "HEAD":
                    try:
                        async for chunk in source.content.iter_chunked(65536):
                            if self.leases.get(key) is not lease:
                                break
                            await response.write(chunk)
                    except (ClientError, TimeoutError, ConnectionError):
                        response.force_close()
                return response
        except (ClientError, TimeoutError) as err:
            raise web.HTTPBadGateway(text="Home Assistant could not reach go2rtc.") from err

    async def websocket(self, req, url, headers, lease, key):
        if not web.WebSocketResponse().can_prepare(req).ok:
            raise web.HTTPBadRequest()
        try:
            remote = await asyncio.wait_for(self.http.ws_connect(
                url, headers=headers, origin=self.origin, heartbeat=20, max_msg_size=WEBSOCKET_LIMIT,
            ), timeout=10)
        except (ClientError, TimeoutError) as err:
            raise web.HTTPBadGateway(text="go2rtc WebSocket connection failed.") from err
        client = web.WebSocketResponse(max_msg_size=WEBSOCKET_LIMIT, heartbeat=20)
        tasks = []
        try:
            await client.prepare(req)
            async def relay(src, dst):
                async for msg in src:
                    if self.leases.get(key) is not lease:
                        break
                    if msg.type == WSMsgType.TEXT:
                        await dst.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await dst.send_bytes(msg.data)
                    else:
                        break

            async def check_lease():
                while self.leases.get(key) is lease and await self.is_admin(lease.user):
                    if lease.expires <= time.monotonic():
                        break
                    await asyncio.sleep(5)

            tasks = [asyncio.create_task(relay(client, remote)),
                     asyncio.create_task(relay(remote, client)),
                     asyncio.create_task(check_lease())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.gather(remote.close(), client.close(), return_exceptions=True)
        return client


def browser_origin(req):
    raw = req.headers.get("Origin") or req.headers.get("Referer")
    if raw:
        try:
            url = URL(raw)
            if url.scheme in {"http", "https"} and url.host and not url.user:
                return str(url.origin())
        except ValueError:
            pass
    return None


def same_origin(req, origin):
    site = req.headers.get("Sec-Fetch-Site")
    if site and site != "same-origin":
        return False
    if "Origin" in req.headers or "Referer" in req.headers:
        return browser_origin(req) == origin
    return site == "same-origin"


def allowed(tail):
    if not PATH.fullmatch(tail) or any(p in {".", ".."} for p in tail.split("/")):
        return False
    if not tail:
        return True
    if tail == "api" or tail.startswith("api/"):
        return tail not in {"api/exit"}
    return tail.endswith((".html", ".js", ".css", ".svg", ".png", ".ico", ".json", ".woff2"))


def proxied_location(base, current, location, panel_path):
    if not location:
        return None
    try:
        dest = current.join(URL(location))
        prefix = base.path.rstrip("/") + "/"
        if dest.origin() != base.origin() or not dest.path.startswith(prefix) or dest.user:
            return None
        if not allowed(dest.path[len(prefix):]):
            return None
        result = URL(panel_path + dest.path[len(prefix):]).with_query(dest.query)
        return str(result.with_fragment(dest.fragment))
    except ValueError:
        return None


def frame_policy(original):
    """Preserve unrelated directives; permit the enclosing HA origin only."""
    policies = [p for header in original for p in header.split(",")] or [""]
    return ", ".join(
        "; ".join([d.strip() for d in policy.split(";")
                   if d.strip() and d.strip().split()[0].lower() != "frame-ancestors"]
                  + ["frame-ancestors 'self'"])
        for policy in policies
    )
