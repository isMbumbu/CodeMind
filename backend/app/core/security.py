"""HTTP-level protection for every request: request size, where state-changing requests come from,
and response headers. Pure ASGI, so it also covers errors raised before routing.

- **Size:** bodies over MAX_REQUEST_BYTES get 413, whether or not they declare Content-Length.
- **Origin:** POST, PUT, PATCH and DELETE requests sent by a browser must come from the frontend
  (or the API's own docs page). The `Origin` header is checked, or `Sec-Fetch-Site` when a browser
  sends no Origin. Session cookies are also SameSite, and this is the second line against CSRF.
  Non-browser clients (curl, scripts) send neither header and are not affected; they need a
  session cookie to do anything that is not public anyway.
- **Headers:** no MIME sniffing, no framing, no referrer, no caching of API responses (they can hold
  private code), a deny-all content security policy on API responses, and HSTS when served over HTTPS.
"""

import ipaddress
import json
from collections.abc import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


class _TooLarge(Exception):
    pass


def origin_of(url: str) -> str:
    """`https://app.example.com/path` -> `https://app.example.com` (scheme://host[:port])."""
    scheme, _, rest = url.partition("://")
    return f"{scheme}://{rest.split('/', 1)[0]}".rstrip("/").lower()


class SecurityMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_origins: Iterable[str],
        max_request_bytes: int,
        hsts: bool,
    ) -> None:
        self.app = app
        self.allowed = {origin_of(o) for o in allowed_origins}
        self.max_bytes = max_request_bytes
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        path: str = scope["path"]

        problem = self._refuse(scope["method"], headers)
        if problem is not None:
            await self._json(send, *problem)
            return
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > self.max_bytes:
            await self._json(send, 413, "The request is too large.")
            return

        received = 0
        too_large = started = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    too_large = True
                    raise _TooLarge
            return message

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if too_large:
                # The app's error handler answers the exception (with a 500): answer 413 instead.
                if not started:
                    started = True
                    await self._json(send, 413, "The request is too large.")
                return
            if message["type"] == "http.response.start":
                started = True
                message["headers"] = self._with_security_headers(message.get("headers", []), path)
            await send(message)

        try:
            await self.app(scope, limited_receive, send_with_headers)
        except _TooLarge:
            if not started:
                await self._json(send, 413, "The request is too large.")

    def _refuse(self, method: str, headers: dict[str, str]) -> tuple[int, str] | None:
        if method in SAFE_METHODS:
            return None
        origin = headers.get("origin")
        if origin and origin != "null":
            if origin_of(origin) not in self.allowed:
                return 403, "Requests from this site are not allowed."
        elif origin == "null" or headers.get("sec-fetch-site") == "cross-site":
            return 403, "Requests from this site are not allowed."
        return None

    def _with_security_headers(self, raw: list[tuple[bytes, bytes]], path: str) -> list[tuple[bytes, bytes]]:
        present = {k.lower() for k, _ in raw}
        extra: list[tuple[bytes, bytes]] = [
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
            (b"cross-origin-resource-policy", b"same-site"),
        ]
        if b"cache-control" not in present and not path.startswith(DOCS_PATHS):
            extra.append((b"cache-control", b"no-store"))
        if b"content-security-policy" not in present and not path.startswith(DOCS_PATHS):
            extra.append((b"content-security-policy", API_CSP.encode()))
        if self.hsts:
            extra.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
        return list(raw) + [(k, v) for k, v in extra if k not in present]

    async def _json(self, send: Send, status: int, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode()
        headers = self._with_security_headers(
            [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())], "/api"
        )
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def client_ip(peer: str | None, forwarded_for: str | None, trusted: Iterable[str]) -> str | None:
    """The client's address. Behind trusted reverse proxies (TRUSTED_PROXIES: addresses or CIDR
    ranges), the rightmost X-Forwarded-For entry that is not a trusted proxy; otherwise the peer.
    X-Forwarded-For from anyone else is ignored, so clients cannot choose their own address."""
    networks = [ipaddress.ip_network(t, strict=False) for t in trusted]

    def is_trusted(address: str) -> bool:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return False
        return any(ip in n for n in networks)

    if peer is None or not networks or not is_trusted(peer):
        return peer
    hops = [h.strip() for h in (forwarded_for or "").split(",") if h.strip()]
    for hop in reversed(hops):
        if not is_trusted(hop):
            return hop
    return hops[0] if hops else peer
