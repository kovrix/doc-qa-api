"""Access code, rate limits, daily cap and the refusal to start unprotected in production.

The limits run against a fake clock. HTTP tests that must get past the limits need the database
(the rolled-back `session` fixture, so they skip without it); those that are refused earlier use a
stub session.
"""

import os
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api import security
from doc_qa_api.api import create_app
from doc_qa_api.config import Settings
from doc_qa_api.security import (
    ConfigurationError,
    DailyCap,
    SlidingWindowLimiter,
    check_serving_config,
    client_ip,
    code_matches,
    configured_code,
)
from tests.test_agent import FakeClient
from tests.test_api import (
    RecordingEmbedder,
    api_client,
    make_settings,
    names,
    parse_sse,
)

CODE = "correct-horse-battery-staple"
AUTH = {"Authorization": f"Bearer {CODE}"}
START = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)  # 14 hours before the next UTC midnight


class FakeClock:
    def __init__(self) -> None:
        self.now = START.timestamp()

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def secured(**overrides: Any) -> Settings:
    return make_settings(environment="production", access_code=CODE, **overrides)


def request_from(peer: str | None = "198.51.100.1", **headers: str) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "headers": [(k.lower().replace("_", "-").encode(), v.encode()) for k, v in headers.items()],
        "client": (peer, 5000) if peer is not None else None,
    }
    return Request(scope)


# --- SlidingWindowLimiter ------------------------------------------------------------------------


def test_limiter_allows_up_to_the_limit_then_says_how_long_to_wait() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(3, 60, clock)
    for _ in range(3):
        assert limiter.hit("ip") is None
        clock.advance(10)

    assert limiter.hit("ip") == 30  # the oldest hit (at 0 s) leaves the window at 60 s; now 30 s


def test_limiter_allows_again_once_the_oldest_hit_expires() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(2, 60, clock)
    assert limiter.hit("ip") is None
    clock.advance(30)
    assert limiter.hit("ip") is None
    assert limiter.hit("ip") == 30

    clock.advance(30)  # the first hit is now exactly one window old
    assert limiter.hit("ip") is None
    assert limiter.hit("ip") == 30  # now the hit from 30 s ago is the oldest


def test_a_refused_attempt_does_not_push_the_wait_out() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(1, 60, clock)
    assert limiter.hit("ip") is None
    clock.advance(10)
    assert limiter.hit("ip") == 50
    clock.advance(10)
    assert limiter.hit("ip") == 40  # hammering did not extend it: still counts from the first hit


def test_the_wait_is_never_zero() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(1, 60, clock)
    limiter.hit("ip")
    clock.advance(59.9)
    assert limiter.hit("ip") == 1  # 0.1 s left rounds up


def test_each_key_has_its_own_budget() -> None:
    limiter = SlidingWindowLimiter(1, 60, FakeClock())
    assert limiter.hit("a") is None
    assert limiter.hit("b") is None
    assert limiter.hit("a") is not None


def test_the_limiter_forgets_old_clients_instead_of_growing_forever(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(security, "MAX_TRACKED_CLIENTS", 3)
    clock = FakeClock()
    limiter = SlidingWindowLimiter(1, 60, clock)
    for key in "abcdefgh":
        limiter.hit(key)
        clock.advance(1)
    assert len(limiter._hits) <= 3  # pyright: ignore[reportPrivateUsage]


def test_expired_clients_are_dropped_before_live_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(security, "MAX_TRACKED_CLIENTS", 3)
    clock = FakeClock()
    limiter = SlidingWindowLimiter(1, 60, clock)
    limiter.hit("stale")
    clock.advance(120)  # "stale" is long outside its window
    limiter.hit("live1")
    limiter.hit("live2")

    limiter.hit("new")  # the table is full: room is made from the stale entry

    assert limiter.hit("live1") is not None  # a live client kept its record, still limited
    assert limiter.hit("live2") is not None


# --- DailyCap ------------------------------------------------------------------------------------


def test_daily_cap_counts_everyone_together_and_waits_for_utc_midnight() -> None:
    clock = FakeClock()
    cap = DailyCap(2, clock)
    assert cap.hit() is None
    assert cap.hit() is None

    assert cap.hit() == 14 * 3600  # 10:00 UTC → 14 h to midnight


def test_daily_cap_resets_at_utc_midnight() -> None:
    clock = FakeClock()
    cap = DailyCap(1, clock)
    cap.hit()
    assert cap.hit() is not None

    clock.advance(14 * 3600 - 1)
    assert cap.hit() == 1  # one second to go
    clock.advance(1)
    assert cap.hit() is None  # a new day


# --- client_ip -----------------------------------------------------------------------------------


def test_without_a_configured_header_the_peer_is_used_and_headers_are_ignored() -> None:
    request = request_from(cf_connecting_ip="203.0.113.5", x_forwarded_for="203.0.113.6")
    assert client_ip(request, None) == "198.51.100.1"


def test_a_configured_header_wins_when_it_holds_an_address() -> None:
    assert client_ip(request_from(cf_connecting_ip="203.0.113.5"), "cf-connecting-ip") == (
        "203.0.113.5"
    )


def test_the_header_name_is_case_insensitive_and_ipv6_is_normalised() -> None:
    request = request_from(cf_connecting_ip="2001:DB8:0:0:0:0:0:1")
    assert client_ip(request, "CF-Connecting-IP") == "2001:db8::1"


@pytest.mark.parametrize(
    "value", ["", "   ", "not-an-ip", "203.0.113.5, 198.51.100.9", "203.0.113.999", "x" * 500]
)
def test_a_missing_or_invalid_header_value_falls_back_to_the_peer(value: str) -> None:
    request = request_from(cf_connecting_ip=value)
    assert client_ip(request, "cf-connecting-ip") == "198.51.100.1"
    assert client_ip(request_from(), "cf-connecting-ip") == "198.51.100.1"  # header absent


def test_no_peer_and_no_header_is_unknown() -> None:
    assert client_ip(request_from(peer=None), None) == "unknown"


# --- access code ---------------------------------------------------------------------------------


def test_code_matches_compares_exactly_and_survives_non_ascii() -> None:
    assert code_matches(CODE, CODE)
    assert not code_matches(CODE + "x", CODE)
    assert not code_matches(CODE[:-1], CODE)
    assert not code_matches("пароль", CODE)  # a str comparison would raise TypeError here


def test_the_code_is_compared_with_secrets_compare_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[bytes, bytes]] = []

    def spy(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return a == b

    monkeypatch.setattr(security.secrets, "compare_digest", spy)
    assert code_matches("a", "a") and not code_matches("a", "b")
    assert calls == [(b"a", b"a"), (b"a", b"b")]


@pytest.mark.parametrize("value", [None, "", "   \n"])
def test_a_blank_code_counts_as_no_code(value: str | None) -> None:
    assert configured_code(make_settings(access_code=value)) is None


def test_the_code_stays_out_of_the_settings_repr() -> None:
    assert CODE not in repr(secured())


# --- start-up: production must not open to everyone ----------------------------------------------


@pytest.mark.parametrize("code", [None, "", "   ", "too-short"])
def test_production_without_a_strong_code_refuses_to_start(code: str | None) -> None:
    settings = make_settings(environment="production", access_code=code)
    with pytest.raises(ConfigurationError, match="DOC_QA_ACCESS_CODE"):
        check_serving_config(settings)
    with pytest.raises(ConfigurationError):
        create_app(settings)


def test_production_with_a_strong_code_starts() -> None:
    assert create_app(secured()) is not None


def test_development_without_a_code_starts_open() -> None:
    assert create_app(make_settings(environment="development", access_code=None)) is not None


def _import_api(**env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "import doc_qa_api.api"],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_importing_the_app_in_production_without_a_code_fails_the_process() -> None:
    # An explicit empty value overrides anything in .env, so this holds on any machine
    result = _import_api(DOC_QA_ENVIRONMENT="production", DOC_QA_ACCESS_CODE="")
    assert result.returncode != 0
    assert "DOC_QA_ACCESS_CODE" in result.stderr


def test_importing_the_app_in_production_with_a_code_works() -> None:
    result = _import_api(DOC_QA_ENVIRONMENT="production", DOC_QA_ACCESS_CODE=CODE)
    assert result.returncode == 0, result.stderr


# --- HTTP: who may call what ---------------------------------------------------------------------

PROTECTED: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/documents", None),
    ("GET", "/documents/1", None),
    ("DELETE", "/documents/1", None),
    ("POST", "/documents", {"title": "T", "text": "Some text."}),
    ("POST", "/ask", {"question": "Anything?"}),
]


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED)
async def test_every_protected_endpoint_rejects_a_request_without_the_code(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    llm, embedder = FakeClient(), RecordingEmbedder()
    async with api_client(settings=secured(), llm=llm, embed_documents=embedder) as http:
        response = await http.request(method, path, json=body)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.headers["content-type"].startswith("application/json")  # not an event stream
    assert llm.requests == [] and embedder.calls == []  # nothing ran, nothing was spent


@pytest.mark.parametrize(
    "authorization",  # str, or bytes for a value httpx cannot encode (a real client may send it)
    [
        "Bearer wrong-code-entirely",
        f"Bearer {CODE}x",  # the right code plus a character
        f"Bearer {CODE[:-1]}",  # a prefix of it
        "Bearer ",
        "Bearer é".encode("latin-1"),  # not ASCII: a plain mismatch, not a server error
        f"Basic {CODE}",  # right code, wrong scheme
        CODE,  # no scheme at all
    ],
)
@pytest.mark.parametrize(("method", "path", "body"), PROTECTED)
async def test_a_wrong_code_is_rejected_everywhere(
    method: str, path: str, body: dict[str, Any] | None, authorization: str | bytes
) -> None:
    raw = authorization if isinstance(authorization, bytes) else authorization.encode()
    headers = httpx.Headers({b"authorization": raw})  # bytes: any value a real client could send
    async with api_client(settings=secured(), headers=headers) as http:
        response = await http.request(method, path, json=body)
    assert response.status_code == 401


async def test_the_code_in_another_place_does_not_count() -> None:
    async with api_client(settings=secured(), headers={"X-Api-Key": CODE}) as http:
        by_header = await http.get("/documents")
        by_query = await http.get(f"/documents?code={CODE}&access_code={CODE}")
    assert by_header.status_code == by_query.status_code == 401


@pytest.mark.parametrize("path", ["/ask", "/documents"])
async def test_authentication_comes_before_validation(path: str) -> None:
    async with api_client(settings=secured()) as http:
        response = await http.post(path, json={})  # invalid body, no code
    assert response.status_code == 401  # not 422: a stranger learns nothing about the schema


@pytest.mark.parametrize("path", ["/ask", "/documents"])
async def test_a_broken_json_body_without_the_code_is_401_not_422(path: str) -> None:
    # FastAPI parses the body before it runs dependencies, so this is the case a dependency misses
    async with api_client(settings=secured()) as http:
        response = await http.post(
            path, content=b'{"question": ', headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 401


async def test_the_right_code_gets_through(session: AsyncSession) -> None:
    async with api_client(session, settings=secured(), headers=AUTH) as http:
        listing = await http.get("/documents")
        asked = await http.post("/ask", json={"question": "Anything?"})

    assert listing.status_code == 200 and listing.json() == []
    assert asked.status_code == 200
    assert names(parse_sse(asked.text)) == ["answer", "done"]  # empty database: no model call


async def test_unknown_paths_do_not_reveal_which_routes_exist() -> None:
    async with api_client(settings=secured()) as http:
        stranger = await http.get("/no-such-route")
        with_code = await http.get("/no-such-route", headers=AUTH)
    assert stranger.status_code == 401  # the same answer as for a real route
    assert with_code.status_code == 404


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test_production_serves_no_docs_or_schema_at_all(path: str) -> None:
    async with api_client(settings=secured()) as http:
        stranger = await http.get(path)
        with_code = await http.get(path, headers=AUTH)
    assert stranger.status_code == 401
    assert with_code.status_code == 404  # not served, even to the code holder


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test_development_keeps_the_docs_open_even_with_a_code_set(path: str) -> None:
    async with api_client(settings=make_settings(access_code=CODE)) as http:
        response = await http.get(path)
    assert response.status_code == 200


async def test_development_with_a_code_still_protects_the_api() -> None:
    async with api_client(settings=make_settings(access_code=CODE)) as http:
        assert (await http.get("/documents")).status_code == 401
        assert (await http.get("/health")).status_code == 200


async def test_an_oversized_body_from_a_stranger_does_no_work() -> None:
    embedder = RecordingEmbedder()
    async with api_client(
        settings=secured(max_request_bytes=1000), embed_documents=embedder
    ) as http:
        response = await http.post("/documents", json={"title": "T", "text": "a" * 5000})
    assert response.status_code in (401, 413)  # refused either way, before anything ran
    assert embedder.calls == []


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, AUTH])
async def test_health_needs_no_code(headers: dict[str, str]) -> None:
    async with api_client(settings=secured(), headers=headers) as http:
        response = await http.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_in_development_without_a_code_everything_is_open() -> None:
    async with api_client(settings=make_settings(access_code=None)) as http:
        response = await http.get("/health")
    assert response.status_code == 200


async def test_the_code_is_compared_in_constant_time_by_the_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[bytes] = []
    real = security.secrets.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        seen.append(a)
        return real(a, b)

    monkeypatch.setattr(security.secrets, "compare_digest", spy)
    async with api_client(settings=secured(), headers={"Authorization": "Bearer guess"}) as http:
        await http.get("/documents")
    assert seen == [b"guess"]


# --- HTTP: rate limits ---------------------------------------------------------------------------


async def post_ask(http: Any, **kw: Any) -> Any:
    return await http.post("/ask", json={"question": "Anything?"}, **kw)


async def test_ask_is_limited_per_ip_with_retry_after_before_any_stream(
    session: AsyncSession,
) -> None:
    clock = FakeClock()
    settings = secured(rate_limit_ask=2, rate_limit_ask_window_seconds=60)
    async with api_client(session, settings=settings, clock=clock, headers=AUTH) as http:
        first, second, third = [await post_ask(http) for _ in range(3)]
        clock.advance(20)
        still_limited = await post_ask(http)
        clock.advance(41)  # 61 s after the first two
        allowed_again = await post_ask(http)

    assert [first.status_code, second.status_code, third.status_code] == [200, 200, 429]
    assert third.headers["retry-after"] == "60"
    assert third.headers["content-type"].startswith("application/json")  # a real 429, not SSE
    assert third.json() == {
        "detail": "Too many questions from your address.",
        "code": "rate_limited",
    }
    assert still_limited.status_code == 429 and still_limited.headers["retry-after"] == "40"
    assert allowed_again.status_code == 200


async def test_uploads_are_limited_per_ip(session: AsyncSession) -> None:
    clock = FakeClock()
    embedder = RecordingEmbedder()
    settings = secured(rate_limit_upload=1, rate_limit_upload_window_seconds=3600)
    body = {"title": "T", "text": "Some text."}
    async with api_client(
        session, settings=settings, clock=clock, headers=AUTH, embed_documents=embedder
    ) as http:
        first = await http.post("/documents", json=body)
        second = await http.post("/documents", json=body)
        clock.advance(3601)
        third = await http.post("/documents", json=body)

    assert [first.status_code, second.status_code, third.status_code] == [201, 429, 201]
    assert second.headers["retry-after"] == "3600"
    assert second.json() == {
        "detail": "Too many uploads from your address.",
        "code": "rate_limited",
    }
    assert len(embedder.calls) == 2  # the refused upload never reached the embedding provider


async def test_the_ask_and_upload_limits_are_separate(session: AsyncSession) -> None:
    settings = secured(rate_limit_ask=1, rate_limit_upload=1)
    async with api_client(
        session, settings=settings, headers=AUTH, embed_documents=RecordingEmbedder()
    ) as http:
        assert (await post_ask(http)).status_code == 200
        assert (await post_ask(http)).status_code == 429
        upload = await http.post("/documents", json={"title": "T", "text": "Text."})
    assert upload.status_code == 201


async def test_requests_refused_earlier_do_not_use_up_the_budget(session: AsyncSession) -> None:
    settings = secured(rate_limit_ask=1)
    async with api_client(session, settings=settings, headers=AUTH) as http:
        for _ in range(3):
            assert (await http.post("/ask", json={})).status_code == 422
            unknown = await http.post("/ask", json={"question": "Hi?", "document_id": 424242})
            assert unknown.status_code == 404
        assert (await post_ask(http)).status_code == 200  # the one allowed request is still there
        assert (await post_ask(http)).status_code == 429


async def test_strangers_cannot_use_up_the_budget_of_the_code_holders(
    session: AsyncSession,
) -> None:
    settings = secured(rate_limit_ask=1, daily_ask_limit=1)
    async with api_client(session, settings=settings) as http:
        for _ in range(5):
            assert (await post_ask(http)).status_code == 401
            wrong = await post_ask(http, headers={"Authorization": "Bearer nope"})
            assert wrong.status_code == 401
        assert (await post_ask(http, headers=AUTH)).status_code == 200


async def test_an_exhausted_limit_does_not_turn_a_wrong_code_into_a_429(
    session: AsyncSession,
) -> None:
    async with api_client(session, settings=secured(rate_limit_ask=1), headers=AUTH) as http:
        await post_ask(http)
        assert (await post_ask(http)).status_code == 429
        wrong = await post_ask(http, headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401  # the limiter says nothing to someone without the code


# --- HTTP: who counts as the same client ---------------------------------------------------------


def from_ip(ip: str) -> dict[str, str]:
    return {**AUTH, "CF-Connecting-IP": ip}


async def test_limits_are_per_client_address_when_the_proxy_header_is_configured(
    session: AsyncSession,
) -> None:
    settings = secured(rate_limit_ask=1, client_ip_header="cf-connecting-ip")
    async with api_client(session, settings=settings) as http:
        a1 = await post_ask(http, headers=from_ip("203.0.113.1"))
        a2 = await post_ask(http, headers=from_ip("203.0.113.1"))
        b1 = await post_ask(http, headers=from_ip("203.0.113.2"))

    assert [a1.status_code, a2.status_code, b1.status_code] == [200, 429, 200]


async def test_a_spoofed_address_header_changes_nothing_unless_configured(
    session: AsyncSession,
) -> None:
    settings = secured(rate_limit_ask=1)  # client_ip_header not set
    async with api_client(session, settings=settings) as http:
        first = await post_ask(http, headers=from_ip("203.0.113.1"))
        second = await post_ask(http, headers=from_ip("203.0.113.2"))  # "another" client

    assert [first.status_code, second.status_code] == [200, 429]  # same peer: same budget


# --- HTTP: the daily cap -------------------------------------------------------------------------


async def test_the_daily_cap_covers_all_clients_and_resets_at_utc_midnight(
    session: AsyncSession,
) -> None:
    clock = FakeClock()
    settings = secured(rate_limit_ask=100, daily_ask_limit=2, client_ip_header="cf-connecting-ip")
    async with api_client(session, settings=settings, clock=clock) as http:
        one = await post_ask(http, headers=from_ip("203.0.113.1"))
        two = await post_ask(http, headers=from_ip("203.0.113.2"))
        three = await post_ask(http, headers=from_ip("203.0.113.3"))  # a third client
        again = await post_ask(http, headers=from_ip("203.0.113.1"))
        clock.advance(14 * 3600)  # midnight UTC
        next_day = await post_ask(http, headers=from_ip("203.0.113.3"))

    assert [one.status_code, two.status_code, three.status_code] == [200, 200, 429]
    assert three.headers["retry-after"] == str(14 * 3600)
    assert three.json() == {
        "detail": "The service's daily question limit is used up.",
        "code": "daily_limit",
    }
    assert three.headers["content-type"].startswith("application/json")
    assert again.status_code == 429
    assert next_day.status_code == 200


async def test_a_client_over_its_own_limit_does_not_eat_the_daily_cap(
    session: AsyncSession,
) -> None:
    settings = secured(rate_limit_ask=1, daily_ask_limit=2, client_ip_header="cf-connecting-ip")
    async with api_client(session, settings=settings) as http:
        a1 = await post_ask(http, headers=from_ip("203.0.113.1"))  # cap 1 of 2
        a2 = await post_ask(http, headers=from_ip("203.0.113.1"))  # refused by its own limit
        b = await post_ask(http, headers=from_ip("203.0.113.2"))  # cap 2 of 2, if a2 cost nothing
        c = await post_ask(http, headers=from_ip("203.0.113.3"))

    assert [a1.status_code, a2.status_code, b.status_code, c.status_code] == [200, 429, 200, 429]
    assert a2.json()["code"] == "rate_limited" and c.json()["code"] == "daily_limit"


async def test_the_daily_cap_does_not_apply_to_uploads_or_reads(session: AsyncSession) -> None:
    settings = secured(daily_ask_limit=1)
    async with api_client(
        session, settings=settings, headers=AUTH, embed_documents=RecordingEmbedder()
    ) as http:
        assert (await post_ask(http)).status_code == 200
        assert (await post_ask(http)).status_code == 429
        assert (await http.get("/documents")).status_code == 200
        assert (
            await http.post("/documents", json={"title": "T", "text": "Text."})
        ).status_code == 201
