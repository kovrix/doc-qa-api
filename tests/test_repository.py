import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.chunking import Chunk as TextChunk
from doc_qa_api.config import Settings
from doc_qa_api.models import Chunk
from doc_qa_api.repository import (
    add_document,
    delete_document,
    document_titles,
    get_document,
    get_document_chunks,
    has_chunks,
    list_documents,
    search,
)
from tests.conftest import basis

pytestmark = pytest.mark.integration


def text_chunks(n: int) -> list[TextChunk]:
    return [TextChunk(index=i, text=f"chunk {i}", start=i * 10, end=i * 10 + 7) for i in range(n)]


async def test_add_document_persists_chunks_with_positions_and_vectors(
    session: AsyncSession,
) -> None:
    doc = await add_document(session, "Title", text_chunks(3), [basis(0), basis(1), basis(2)])
    assert doc.id is not None
    rows = (
        await session.scalars(
            select(Chunk).where(Chunk.document_id == doc.id).order_by(Chunk.index)
        )
    ).all()
    assert [(c.index, c.text, c.start, c.end) for c in rows] == [
        (0, "chunk 0", 0, 7),
        (1, "chunk 1", 10, 17),
        (2, "chunk 2", 20, 27),
    ]
    assert list(rows[1].embedding)[:3] == [0.0, 1.0, 0.0]


async def test_add_document_rejects_mismatched_lengths(session: AsyncSession) -> None:
    with pytest.raises(ValueError, match="3 chunks but 2 vectors"):
        await add_document(session, "T", text_chunks(3), [basis(0), basis(1)])


async def test_add_document_with_no_chunks(session: AsyncSession) -> None:
    doc = await add_document(session, "Empty", [], [])
    assert doc.id is not None
    count = await session.scalar(select(func.count()).select_from(Chunk))
    assert count == 0


async def test_search_ranks_by_cosine_similarity_with_scores(session: AsyncSession) -> None:
    await add_document(session, "T", text_chunks(3), [basis(0), basis(1), basis(2)])
    query = [a + b for a, b in zip(basis(0), basis(1, scale=0.5), strict=True)]  # e0 + 0.5*e1
    hits = await search(session, query, k=3)
    assert [h.chunk.index for h in hits[:2]] == [0, 1]
    assert hits[0].score == pytest.approx(0.8944, abs=1e-3)  # 1 / sqrt(1.25)
    assert hits[1].score == pytest.approx(0.4472, abs=1e-3)  # 0.5 / sqrt(1.25)
    assert hits[2].score == pytest.approx(0.0, abs=1e-6)


async def test_search_identical_vector_scores_one_and_scale_does_not_matter(
    session: AsyncSession,
) -> None:
    await add_document(session, "T", text_chunks(2), [basis(0), basis(1)])
    hits = await search(session, basis(1, scale=7.0), k=1)
    assert len(hits) == 1
    assert hits[0].chunk.index == 1
    assert hits[0].score == pytest.approx(1.0)


async def test_search_respects_k(session: AsyncSession) -> None:
    await add_document(session, "T", text_chunks(5), [basis(i) for i in range(5)])
    assert len(await search(session, basis(0), k=2)) == 2
    assert len(await search(session, basis(0), k=50)) == 5


async def test_search_filters_by_document(session: AsyncSession) -> None:
    a = await add_document(session, "A", text_chunks(2), [basis(0), basis(1)])
    b = await add_document(session, "B", text_chunks(2), [basis(0), basis(2)])
    hits = await search(session, basis(0), k=10, document_id=b.id)
    assert {h.chunk.document_id for h in hits} == {b.id}
    assert len(hits) == 2  # filtered search is not cut short by the other document's rows
    unfiltered = await search(session, basis(0), k=10)
    assert {h.chunk.document_id for h in unfiltered} == {a.id, b.id}


async def test_search_unknown_document_returns_nothing(session: AsyncSession) -> None:
    await add_document(session, "T", text_chunks(1), [basis(0)])
    assert await search(session, basis(0), k=5, document_id=-1) == []


async def test_search_rejects_bad_k(session: AsyncSession) -> None:
    with pytest.raises(ValueError):
        await search(session, basis(0), k=0)


# --- Hand-set vectors against real Postgres: ordering, filter, cascade, HNSW path -------------


def vec2(x: float, y: float) -> list[float]:
    """A vector living in the first two dimensions only, so cosine values are checkable by hand."""
    v = basis(0, scale=x)
    v[1] = y
    return v


async def count_chunks(session: AsyncSession, document_id: int | None = None) -> int:
    stmt = select(func.count()).select_from(Chunk)
    if document_id is not None:
        stmt = stmt.where(Chunk.document_id == document_id)
    return (await session.scalar(stmt)) or 0


async def test_topk_order_and_exact_scores_including_negative(session: AsyncSession) -> None:
    # Query (1, 0.2). Hand-computed cosine similarity:
    #   (1, 0) -> 0.9806   (1, 1) -> 0.8321   (0, 1) -> 0.1961   (-1, 0) -> -0.9806
    await add_document(
        session,
        "T",
        text_chunks(4),
        [vec2(-1, 0), vec2(0, 1), vec2(1, 1), vec2(1, 0)],  # deliberately not sorted
    )
    hits = await search(session, vec2(1, 0.2), k=4)
    assert [h.chunk.index for h in hits] == [3, 2, 1, 0]
    assert [h.score for h in hits] == pytest.approx([0.9806, 0.8321, 0.1961, -0.9806], abs=1e-3)
    top2 = await search(session, vec2(1, 0.2), k=2)
    assert [h.chunk.index for h in top2] == [3, 2]  # top-k is a prefix of the full ranking


async def test_filter_applies_before_limit_not_after(session: AsyncSession) -> None:
    # Document A owns the 3 closest chunks. A filter applied AFTER the limit would return
    # nothing for B with k=3; it must return B's best 3 instead.
    a = await add_document(session, "A", text_chunks(3), [vec2(1, 0), vec2(1, 0.1), vec2(1, 0.2)])
    b = await add_document(session, "B", text_chunks(3), [vec2(0, 1), vec2(-1, 0), vec2(0, -1)])
    hits = await search(session, vec2(1, 0), k=3, document_id=b.id)
    assert [h.chunk.document_id for h in hits] == [b.id] * 3
    assert [h.chunk.index for h in hits] == [0, 2, 1]  # 0.0, 0.0 (tie), then -1.0
    assert hits[-1].chunk.index == 1
    assert hits[-1].score == pytest.approx(-1.0)
    assert a.id != b.id


async def test_k_larger_than_row_count_does_not_fail(session: AsyncSession) -> None:
    assert await search(session, basis(0), k=1000) == []  # empty table
    doc = await add_document(session, "T", text_chunks(3), [basis(0), basis(1), basis(2)])
    assert len(await search(session, basis(0), k=1000)) == 3
    assert len(await search(session, basis(0), k=1000, document_id=doc.id)) == 3
    assert len(await search(session, basis(0), k=10**6)) == 3


async def test_orm_delete_cascades_to_chunks_of_that_document_only(session: AsyncSession) -> None:
    a = await add_document(session, "A", text_chunks(3), [basis(0), basis(1), basis(2)])
    b = await add_document(session, "B", text_chunks(2), [basis(3), basis(4)])
    assert await count_chunks(session) == 5
    await session.delete(a)
    await session.flush()
    assert await count_chunks(session, a.id) == 0
    assert await count_chunks(session, b.id) == 2


async def test_database_level_cascade_without_the_orm(session: AsyncSession) -> None:
    """A plain SQL DELETE (no ORM cascade) must also remove the chunks: ON DELETE CASCADE."""
    a = await add_document(session, "A", text_chunks(3), [basis(0), basis(1), basis(2)])
    b = await add_document(session, "B", text_chunks(1), [basis(3)])
    await session.execute(text("delete from documents where id = :id"), {"id": a.id})
    assert await count_chunks(session, a.id) == 0
    assert await count_chunks(session, b.id) == 1


async def test_deleted_chunks_disappear_from_search(session: AsyncSession) -> None:
    a = await add_document(session, "A", text_chunks(1), [basis(0)])
    b = await add_document(session, "B", text_chunks(1), [basis(1)])
    await session.execute(text("delete from documents where id = :id"), {"id": a.id})
    hits = await search(session, basis(0), k=5)
    assert [h.chunk.document_id for h in hits] == [b.id]


async def test_search_works_through_the_hnsw_index(session: AsyncSession) -> None:
    await add_document(
        session, "T", text_chunks(4), [vec2(-1, 0), vec2(0, 1), vec2(1, 1), vec2(1, 0)]
    )
    await session.execute(text("set local enable_seqscan = off"))  # tiny table: force the index
    plan = "\n".join(
        row[0]
        for row in await session.execute(
            text("explain select id from chunks order by embedding <=> :q limit 2"),
            {"q": str(vec2(1, 0.2))},
        )
    )
    assert "ix_chunks_embedding_hnsw" in plan, plan
    hits = await search(session, vec2(1, 0.2), k=4)
    assert [h.chunk.index for h in hits] == [3, 2, 1, 0]


async def force_filtered_hnsw_path(session: AsyncSession, document_id_for_plan: int) -> None:
    """Make the planner use HNSW for a `WHERE document_id = ...` vector query.

    With the btree indexes on document_id present, Postgres filters by them and sorts, never
    touching HNSW. Dropping them is safe here: the fixture's outer transaction is rolled back.
    """
    await session.execute(text("drop index ix_chunks_document_id"))
    await session.execute(text("alter table chunks drop constraint uq_chunks_document_id_index"))
    await session.execute(text("set local enable_seqscan = off"))
    plan = "\n".join(
        row[0]
        for row in await session.execute(
            text(
                "explain select id from chunks where document_id = :d "
                "order by embedding <=> :q limit 100"
            ),
            {"d": document_id_for_plan, "q": str(basis(0))},
        )
    )
    assert "ix_chunks_embedding_hnsw" in plan, plan


async def two_documents_of_30(session: AsyncSession) -> tuple[int, int]:
    """60 chunks (> hnsw.ef_search = 40); every vector orthogonal to every other."""
    a = await add_document(session, "A", text_chunks(30), [basis(i) for i in range(30)])
    b = await add_document(session, "B", text_chunks(30), [basis(30 + i) for i in range(30)])
    return a.id, b.id


# Approximate search guarantees neither an exact count nor the exact set. Measured on this data
# (every vector orthogonal to every other, so all distances tie and the HNSW graph is poor):
# 13..30 of document B's 30 rows come back from run to run, even on a freshly built index. A recall
# floor would therefore be a flaky test, so the HNSW tests assert invariants that always hold.
# (RECALL_FLOOR is only used by the control test below, where the result is ~1 row.)
RECALL_FLOOR = 24  # 80% of the 30 rows of document B


async def test_filtered_search_through_hnsw_is_precise_and_not_empty(
    session: AsyncSession,
) -> None:
    """The query is closest to document A, so B's rows are not among the first 40 HNSW
    candidates. With iterative scan on (pgvector default) the scan continues past them, so we
    get B's rows (never A's, never duplicates), though not necessarily all 30."""
    _, b_id = await two_documents_of_30(session)
    await force_filtered_hnsw_path(session, b_id)
    assert (await session.scalar(text("show hnsw.iterative_scan"))) == "strict_order"
    hits = await search(session, basis(0), k=100, document_id=b_id)
    assert hits, "iterative scan should reach document B's rows"
    assert {h.chunk.document_id for h in hits} == {b_id}  # precision: nothing from document A
    assert len({h.chunk.id for h in hits}) == len(hits)  # no duplicates


async def test_without_iterative_scan_the_filtered_hnsw_search_comes_back_short(
    session: AsyncSession,
) -> None:
    """Control: proves the setup really exercises the trap, so the test above means something.
    Observed 1 of 30 rows on pgvector 1.0.0; asserted only as 'below the recall floor'."""
    _, b_id = await two_documents_of_30(session)
    await force_filtered_hnsw_path(session, b_id)
    await session.execute(text("set local hnsw.iterative_scan = off"))
    hits = await search(session, basis(0), k=100, document_id=b_id)
    assert len(hits) < RECALL_FLOOR


async def test_search_sets_ef_search_from_settings_regardless_of_session_state(
    session: AsyncSession,
) -> None:
    await session.execute(text("set local hnsw.ef_search = 5"))  # stale state from "elsewhere"
    await search(session, basis(0), k=1, settings=Settings(hnsw_ef_search=77))
    assert await session.scalar(text("show hnsw.ef_search")) == "77"
    await search(session, basis(0), k=1)  # default settings
    assert await session.scalar(text("show hnsw.ef_search")) == "40"


async def test_search_ef_search_is_discarded_at_transaction_end(session: AsyncSession) -> None:
    """SET LOCAL semantics: the value must not leak into later transactions of a pooled
    connection. Checked on a savepoint, which also scopes set_config(..., true)."""
    nested = await session.begin_nested()
    await search(session, basis(0), k=1, settings=Settings(hnsw_ef_search=77))
    await nested.rollback()
    assert await session.scalar(text("show hnsw.ef_search")) == "40"


# --- document listing, lookup and deletion -----------------------------------------------------


async def test_list_documents_counts_chunks_newest_first(session: AsyncSession) -> None:
    await session.execute(text("delete from documents"))
    first = await add_document(session, "First", text_chunks(3), [basis(0), basis(1), basis(2)])
    empty = await add_document(session, "Empty", [], [])
    last = await add_document(session, "Last", text_chunks(1), [basis(3)])

    listing = await list_documents(session)

    # created_at is the transaction start in this test, so the id breaks the tie: newest first
    assert [(d.id, d.title, d.chunk_count) for d in listing] == [
        (last.id, "Last", 1),
        (empty.id, "Empty", 0),
        (first.id, "First", 3),
    ]
    assert listing[0].created_at is not None


async def test_get_document_returns_a_summary_or_none(session: AsyncSession) -> None:
    doc = await add_document(session, "One", text_chunks(2), [basis(0), basis(1)])
    summary = await get_document(session, doc.id)
    assert summary is not None
    assert (summary.id, summary.title, summary.chunk_count) == (doc.id, "One", 2)
    assert await get_document(session, doc.id + 1_000_000) is None


async def test_delete_document_cascades_to_chunks_and_reports_missing(
    session: AsyncSession,
) -> None:
    keep = await add_document(session, "Keep", text_chunks(1), [basis(0)])
    gone = await add_document(session, "Gone", text_chunks(2), [basis(1), basis(2)])

    assert await delete_document(session, gone.id) is True
    assert await delete_document(session, gone.id) is False  # already deleted

    left = (await session.scalars(select(Chunk.document_id))).all()
    assert set(left) == {keep.id}
    assert await get_document(session, gone.id) is None


async def test_document_titles_maps_ids_and_skips_unknown_ones(session: AsyncSession) -> None:
    a = await add_document(session, "Alpha", [], [])
    b = await add_document(session, "Beta", [], [])
    assert await document_titles(session, {a.id, b.id, b.id + 1_000_000}) == {
        a.id: "Alpha",
        b.id: "Beta",
    }
    assert await document_titles(session, set()) == {}


async def test_has_chunks_looks_anywhere_or_inside_one_document(session: AsyncSession) -> None:
    assert await has_chunks(session) is False  # the fixture starts from an empty database
    empty = await add_document(session, "Empty", [], [])
    assert await has_chunks(session) is False and await has_chunks(session, empty.id) is False
    full = await add_document(session, "Full", text_chunks(1), [basis(0)])
    assert await has_chunks(session) is True
    assert await has_chunks(session, full.id) is True
    assert await has_chunks(session, empty.id) is False
    assert await has_chunks(session, full.id + 1_000_000) is False


async def test_get_document_chunks_returns_them_in_order_without_embeddings(
    session: AsyncSession,
) -> None:
    doc = await add_document(session, "Doc", text_chunks(3), [basis(2), basis(0), basis(1)])
    other = await add_document(session, "Other", text_chunks(1), [basis(3)])

    chunks = await get_document_chunks(session, doc.id)

    assert chunks == text_chunks(3)  # in index order, not in vector or insertion order
    assert await get_document_chunks(session, other.id) == text_chunks(1)
    assert await get_document_chunks(session, doc.id + 1_000_000) == []
