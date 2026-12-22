"""The engine survives the database closing connections the pool is still holding."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from doc_qa_api import db
from doc_qa_api.config import Settings, get_settings
from doc_qa_api.db import make_engine


def test_the_engine_pings_pooled_connections_before_using_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create(url: str, **kwargs: Any) -> None:
        captured.update(url=url, **kwargs)

    monkeypatch.setattr(db, "create_async_engine", fake_create)
    make_engine(Settings(database_url="postgresql+asyncpg://u:p@h/d", db_pool_size=3))  # pyright: ignore[reportArgumentType]

    assert captured["pool_pre_ping"] is True
    assert captured["pool_size"] == 3  # the other options are still passed on


def test_make_engine_without_a_url_says_what_to_set() -> None:
    with pytest.raises(RuntimeError, match="DOC_QA_DATABASE_URL"):
        make_engine(Settings(database_url=None))


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    settings = get_settings()
    if settings.database_url is None:
        pytest.skip("DOC_QA_DATABASE_URL is not set")
    one_connection = settings.model_copy(update={"db_pool_size": 1})
    engine = make_engine(one_connection)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("select 1"))
    except OSError as exc:
        await engine.dispose()
        pytest.skip(f"database unreachable: {exc}")
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_a_connection_the_server_closed_is_replaced_not_handed_out(
    engine: AsyncEngine,
) -> None:
    async with engine.connect() as conn:
        pid = (await conn.execute(text("select pg_backend_pid()"))).scalar_one()
    # The connection is back in the pool. Now the server closes it, as Neon does when idle.
    url = get_settings().database_url
    assert url is not None
    admin = create_async_engine(url.get_secret_value())
    try:
        async with admin.connect() as conn:
            await conn.execute(text("select pg_terminate_backend(:pid)"), {"pid": pid})
    finally:
        await admin.dispose()

    async with engine.connect() as conn:  # without pre-ping this would hit the dead connection
        assert (await conn.execute(text("select 1"))).scalar_one() == 1
        assert (await conn.execute(text("select pg_backend_pid()"))).scalar_one() != pid
