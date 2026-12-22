"""Neon's connection string, as the console shows it, must become one asyncpg accepts."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from doc_qa_api.config import get_settings
from doc_qa_api.dburl import masked, to_asyncpg_url

NEON = (
    "postgresql://neondb_owner:s3cretPass@ep-cool-sun-123456.eu-central-1.aws.neon.tech/doc_qa"
    "?sslmode=require&channel_binding=require"
)
EXPECTED = (
    "postgresql+asyncpg://neondb_owner:s3cretPass@ep-cool-sun-123456.eu-central-1.aws.neon.tech/"
    "doc_qa?ssl=require"
)


def query_of(url: str) -> dict[str, str | tuple[str, ...]]:
    return dict(make_url(url).query)


def test_the_connection_string_neon_shows_becomes_an_asyncpg_url() -> None:
    assert to_asyncpg_url(NEON) == EXPECTED


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+asyncpg"])
def test_every_postgres_scheme_ends_up_on_the_asyncpg_driver(scheme: str) -> None:
    converted = to_asyncpg_url(f"{scheme}://u:p@host/db?sslmode=require")
    assert converted.startswith("postgresql+asyncpg://u:p@host/db")


@pytest.mark.parametrize("mode", ["disable", "prefer", "require", "verify-ca", "verify-full"])
def test_sslmode_keeps_its_value_under_the_name_asyncpg_knows(mode: str) -> None:
    assert query_of(to_asyncpg_url(f"postgresql://u:p@h/d?sslmode={mode}")) == {"ssl": mode}


def test_an_ssl_that_is_already_there_wins_over_sslmode() -> None:
    converted = to_asyncpg_url("postgresql://u:p@h/d?sslmode=disable&ssl=require")
    assert query_of(converted) == {"ssl": "require"}


def test_it_is_idempotent() -> None:
    assert to_asyncpg_url(EXPECTED) == EXPECTED
    assert to_asyncpg_url(to_asyncpg_url(NEON)) == EXPECTED


def test_other_parameters_and_the_port_are_left_alone() -> None:
    converted = to_asyncpg_url("postgresql://u:p@h:6543/d?sslmode=require&application_name=doc-qa")
    assert query_of(converted) == {"ssl": "require", "application_name": "doc-qa"}
    assert ":6543/" in converted


def test_a_url_without_a_query_just_gets_the_driver() -> None:
    assert to_asyncpg_url("postgres://u:p@h/d") == "postgresql+asyncpg://u:p@h/d"


def test_surrounding_whitespace_from_a_paste_is_ignored() -> None:
    assert to_asyncpg_url(f"  {NEON}\n") == EXPECTED


def test_a_password_with_special_characters_survives_a_round_trip() -> None:
    raw = "postgresql://u:p%40ss%2Fword%3A1@h/d?sslmode=require"  # p@ss/word:1, percent-encoded
    converted = to_asyncpg_url(raw)
    assert make_url(converted).password == "p@ss/word:1"
    assert make_url(to_asyncpg_url(converted)).password == "p@ss/word:1"


@pytest.mark.parametrize("bad", ["", "   ", "not a url", "mysql://u:p@h/d", "sqlite:///x.db"])
def test_anything_that_is_not_a_postgres_url_is_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        to_asyncpg_url(bad)


def test_the_error_does_not_echo_the_url_it_was_given() -> None:
    with pytest.raises(ValueError) as caught:
        to_asyncpg_url("mysql://user:topsecretpw@host/db")
    assert "topsecretpw" not in str(caught.value)


def test_masked_hides_the_password_and_keeps_the_rest() -> None:
    shown = masked(EXPECTED)
    assert "s3cretPass" not in shown
    assert "***" in shown and "ep-cool-sun-123456" in shown and "ssl=require" in shown


# --- against a real server: the point of the module --------------------------------------------


async def connects(url: str) -> None:
    engine: AsyncEngine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("select 1"))
    finally:
        await engine.dispose()


@pytest.fixture
async def local_url() -> AsyncIterator[str]:
    """The configured database, or a skip: unset, or set but not running (like conftest does)."""
    configured = get_settings().database_url
    if configured is None:
        pytest.skip("DOC_QA_DATABASE_URL is not set")
    url = configured.get_secret_value()
    try:
        await connects(url)
    except OSError as exc:
        pytest.skip(f"database unreachable: {exc}")
    yield url


@pytest.mark.integration
async def test_the_raw_neon_style_url_fails_and_the_converted_one_connects(local_url: str) -> None:
    # The local server has no TLS, so ask for sslmode=disable; the point is the parameter names
    raw = (
        make_url(local_url)
        .set(drivername="postgresql", query={"sslmode": "disable", "channel_binding": "disable"})
        .render_as_string(hide_password=False)
    )

    with pytest.raises(TypeError, match="unexpected keyword argument"):
        await connects(
            raw.replace("postgresql://", "postgresql+asyncpg://", 1)
        )  # why this module exists
    await connects(to_asyncpg_url(raw))
