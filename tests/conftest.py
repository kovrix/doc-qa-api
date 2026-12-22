from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.config import get_settings
from doc_qa_api.db import make_engine
from doc_qa_api.models import EMBEDDING_DIM


def basis(i: int, *, scale: float = 1.0) -> list[float]:
    """Unit vector e_i (scaled): cosine similarity between different basis vectors is 0."""
    vec = [0.0] * EMBEDDING_DIM
    vec[i] = scale
    return vec


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """A session on the real Postgres whose work is rolled back at the end of the test.

    Skips when the database is unreachable or the schema is missing, so the unit tests
    still run without docker. Run `docker compose up -d && uv run alembic upgrade head`.
    """
    if get_settings().database_url is None:
        pytest.skip("DOC_QA_DATABASE_URL is not set")
    engine = make_engine()
    try:
        conn = await engine.connect()
    except OSError as exc:
        await engine.dispose()
        pytest.skip(f"database unreachable: {exc}")
    try:
        if (await conn.execute(text("select to_regclass('public.chunks')"))).scalar() is None:
            pytest.skip("schema missing: run `uv run alembic upgrade head`")
        await conn.rollback()
        outer = await conn.begin()
        # Every test rolls back, and each rolled-back insert leaves dead entries in the HNSW
        # graph until VACUUM. They make approximate search miss rows (recall collapses after a
        # few dozen runs), so rebuild the index from live rows first. REINDEX is transactional:
        # the rollback below puts the original index back.
        # REINDEX needs an exclusive lock on `chunks`: wait for it for a few seconds only, so a
        # long-running scratch script (they hold a transaction open) fails the tests quickly with
        # "lock timeout" instead of hanging them.
        await conn.execute(text("set local lock_timeout = '10s'"))
        # Tests assume an empty database, but the dev database may hold real uploads (the API
        # writes there). Hide them inside this transaction; the rollback brings them back.
        await conn.execute(text("delete from documents"))
        await conn.execute(text("reindex index ix_chunks_embedding_hnsw"))
        # Savepoint mode: session.commit() inside a test cannot escape the outer rollback.
        async with AsyncSession(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as s:
            yield s
        await outer.rollback()
    finally:
        await conn.close()
        await engine.dispose()
