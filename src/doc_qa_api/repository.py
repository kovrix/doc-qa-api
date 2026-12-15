"""Data access only: no chunking, embedding or business rules here.

Functions take an AsyncSession and never commit; the caller owns the transaction
(add_document only flushes, so generated ids are available).
"""

from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.chunking import Chunk as TextChunk
from doc_qa_api.config import Settings, get_settings
from doc_qa_api.models import Chunk, Document


@dataclass(frozen=True)
class SearchHit:
    chunk: Chunk
    score: float  # cosine similarity = 1 - cosine distance; 1.0 means identical direction


async def add_document(
    session: AsyncSession,
    title: str,
    chunks: list[TextChunk],
    vectors: list[list[float]],
) -> Document:
    """Insert a document with its chunks; `vectors[i]` is the embedding of `chunks[i]`."""
    if len(chunks) != len(vectors):
        raise ValueError(f"{len(chunks)} chunks but {len(vectors)} vectors")
    document = Document(
        title=title,
        chunks=[
            Chunk(index=c.index, text=c.text, start=c.start, end=c.end, embedding=v)
            for c, v in zip(chunks, vectors, strict=True)
        ],
    )
    session.add(document)
    await session.flush()
    return document


async def search(
    session: AsyncSession,
    query_vec: list[float],
    *,
    k: int,
    document_id: int | None = None,
    settings: Settings | None = None,
) -> list[SearchHit]:
    """Return up to `k` chunks closest to `query_vec`, best first, optionally within one document.

    Uses cosine distance (<=>) to match the HNSW index's vector_cosine_ops. HNSW is approximate:
    the result can differ from an exact scan, and a filtered search through the index can come
    back with fewer than `k` rows even when more match. pgvector's iterative scan
    (hnsw.iterative_scan) reduces that problem by continuing the scan, but does not remove it:
    it stops after hnsw.max_scan_tuples (default 20000) tuples. While the corpus is small,
    Postgres answers filtered queries with the btree on document_id plus an exact sort, which
    is not approximate; once the corpus grows, measure the filtered recall on real data.

    `hnsw.ef_search` is set from settings with SET LOCAL semantics (lasts until the end of the
    current transaction), so the result does not depend on whatever the session had before.
    Without an index scan (small tables) the setting is simply unused.
    """
    if k < 1:
        raise ValueError("k must be >= 1")
    settings = settings or get_settings()
    # set_config(..., true) is SET LOCAL that accepts a bind parameter; SET LOCAL itself does not.
    await session.execute(
        text("select set_config('hnsw.ef_search', :value, true)"),
        {"value": str(settings.hnsw_ef_search)},
    )
    distance = Chunk.embedding.cosine_distance(query_vec)
    stmt = select(Chunk, (1 - distance).label("score")).order_by(distance).limit(k)
    if document_id is not None:
        stmt = stmt.where(Chunk.document_id == document_id)
    rows = await session.execute(stmt)
    return [SearchHit(chunk=chunk, score=float(score)) for chunk, score in rows.all()]
