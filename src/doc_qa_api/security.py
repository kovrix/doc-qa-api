"""Who may use the API and how much: access code, per-IP rate limits and a daily cap.

Pure logic with an injectable clock; api.py wires it into FastAPI. Every counter lives in this
process's memory, which is enough for one process but means a restart resets them (and several
worker processes would each keep their own).
"""

import ipaddress
import math
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from doc_qa_api.config import Settings

Clock = Callable[[], float]  # seconds since the epoch

MIN_ACCESS_CODE_LENGTH = 16
SECONDS_PER_DAY = 86_400
# Bound on distinct clients remembered by one limiter, so many addresses cannot grow memory
# without end. When full, expired entries go first, then the oldest clients.
MAX_TRACKED_CLIENTS = 10_000


class ConfigurationError(RuntimeError):
    """The settings are unsafe to serve with. Raised at startup so the app never opens up."""


class RateLimited(Exception):
    """Raised before any work (and before an SSE stream starts) so the client gets a real 429."""

    def __init__(self, code: str, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


# --- access code ---------------------------------------------------------------------------------


def configured_code(settings: Settings) -> str | None:
    """The access code, or None when unset or blank (an empty variable must not mean "no lock")."""
    if settings.access_code is None:
        return None
    code = settings.access_code.get_secret_value()
    return code if code.strip() else None


def check_serving_config(settings: Settings) -> None:
    """Refuse to start in production without a strong access code."""
    if settings.environment != "production":
        return
    code = configured_code(settings)
    if code is None:
        raise ConfigurationError(
            "DOC_QA_ACCESS_CODE must be set when DOC_QA_ENVIRONMENT=production: "
            "without it every endpoint, and your API budget, would be open to anyone."
        )
    if len(code) < MIN_ACCESS_CODE_LENGTH:
        raise ConfigurationError(
            f"DOC_QA_ACCESS_CODE must be at least {MIN_ACCESS_CODE_LENGTH} characters in "
            "production (try: python -c 'import secrets; print(secrets.token_urlsafe(24))')."
        )


def code_matches(supplied: str, expected: str) -> bool:
    """Constant-time comparison. Bytes, so a non-ASCII attempt is a mismatch, not a TypeError."""
    return secrets.compare_digest(supplied.encode(), expected.encode())


# Served without the code. Docs and the OpenAPI schema are public outside production only (in
# production they are not served at all, see create_app).
HEALTH_PATH = "/health"
DOCS_PATHS = frozenset({"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"})


class AccessMiddleware:
    """Rejects every HTTP request without the access code, except the public paths.

    A pure ASGI middleware instead of a route dependency on purpose: FastAPI reads and parses the
    body *before* it runs dependencies, so a dependency answers broken JSON with 422 and leaks the
    schema to strangers. Here the check comes first, before routing and before the body is read,
    so unknown paths and malformed bodies get the same 401 as everything else.
    """

    def __init__(self, app: ASGIApp, code: str | None, public_paths: frozenset[str]) -> None:
        self.app = app
        self._code = code  # None: access control is off (development without a code)
        self._public = public_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._code is None or scope["type"] != "http" or scope["path"] in self._public:
            await self.app(scope, receive, send)
            return
        scheme, _, supplied = Headers(scope=scope).get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and code_matches(supplied.strip(), self._code):
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": "Invalid or missing access code."},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
        await response(scope, receive, send)


# --- who is asking -------------------------------------------------------------------------------


def client_ip(request: Request, header: str | None) -> str:
    """The key for per-client limits.

    Without `header` this is the peer address (behind a proxy: the proxy's, so everyone shares one
    budget). With it, the header's value is used when it is a valid IP address; anything else
    (missing, blank, not an address) falls back to the peer, so a client cannot use the header to
    store arbitrary strings or to pick its own bucket unless the proxy lets it.
    """
    if header is not None:
        value = request.headers.get(header, "").strip()
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            pass
    return request.client.host if request.client else "unknown"


# --- limits --------------------------------------------------------------------------------------


class SlidingWindowLimiter:
    """At most `limit` hits per key within any `window` seconds."""

    def __init__(self, limit: int, window_seconds: int, clock: Clock = time.time) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str) -> int | None:
        """Record a hit. None means allowed; otherwise the seconds to wait before it would be.

        A refused attempt is not recorded, so hammering the endpoint does not push the wait out.
        """
        now = self._clock()
        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= MAX_TRACKED_CLIENTS:
                self._make_room(now)
            hits = self._hits[key] = deque()
        while hits and hits[0] <= now - self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return max(1, math.ceil(hits[0] + self._window - now))
        hits.append(now)
        return None

    def _make_room(self, now: float) -> None:
        cutoff = now - self._window
        for key in [k for k, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            del self._hits[key]
        while len(self._hits) >= MAX_TRACKED_CLIENTS:  # still full: forget the oldest clients
            del self._hits[next(iter(self._hits))]


class DailyCap:
    """At most `limit` hits per UTC day for everybody together."""

    def __init__(self, limit: int, clock: Clock = time.time) -> None:
        self._limit = limit
        self._clock = clock
        self._day = -1
        self._count = 0

    def hit(self) -> int | None:
        """None when allowed; otherwise the seconds until the next UTC midnight."""
        now = self._clock()
        day = int(now // SECONDS_PER_DAY)
        if day != self._day:
            self._day, self._count = day, 0
        if self._count >= self._limit:
            return max(1, math.ceil((day + 1) * SECONDS_PER_DAY - now))
        self._count += 1
        return None


@dataclass(frozen=True)
class Limits:
    ask: SlidingWindowLimiter
    upload: SlidingWindowLimiter
    daily_ask: DailyCap

    @classmethod
    def from_settings(cls, settings: Settings, clock: Clock = time.time) -> Limits:
        return cls(
            ask=SlidingWindowLimiter(
                settings.rate_limit_ask, settings.rate_limit_ask_window_seconds, clock
            ),
            upload=SlidingWindowLimiter(
                settings.rate_limit_upload, settings.rate_limit_upload_window_seconds, clock
            ),
            daily_ask=DailyCap(settings.daily_ask_limit, clock),
        )
