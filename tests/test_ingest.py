import threading
from typing import Any, cast

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api import ingest as ingest_module
from doc_qa_api.chunking import Chunk as TextChunk
from doc_qa_api.config import Settings
from doc_qa_api.embeddings import EmbeddingError, EmbeddingResult
from doc_qa_api.ingest import ingest_document
from doc_qa_api.models import Chunk, Document
from doc_qa_api.repository import search
from tests.conftest import basis

# Orchestration tests never touch the session (add_document is replaced).
NO_SESSION = cast(AsyncSession, None)
SETTINGS = Settings(chunk_max_chars=40, chunk_overlap=0)
TEXT = "Alpha is first. Beta is second.\n\nGamma is third. Delta is fourth."


class FakeEmbedder:
    """Vector i is the basis vector e_i, so chunk i is found by searching with basis(i)."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.thread: int | None = None

    def __call__(self, texts: list[str]) -> EmbeddingResult:
        self.calls.append(texts)
        self.thread = threading.get_ident()
        return EmbeddingResult([basis(i) for i in range(len(texts))], total_tokens=len(texts))


class Recorder:
    """Stands in for add_document so the orchestration can be tested without a database."""

    def __init__(self) -> None:
        self.args: tuple[Any, ...] | None = None

    async def __call__(
        self, session: Any, title: str, chunks: list[TextChunk], vectors: Any
    ) -> str:
        self.args = (title, chunks, vectors)
        return "doc"


async def test_pipeline_order_and_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder()
    monkeypatch.setattr(ingest_module, "add_document", recorder)
    embedder = FakeEmbedder()
    result = await ingest_document(
        NO_SESSION,
        "My doc",
        TEXT,
        embed=embedder,
        settings=SETTINGS,
    )
    assert result == "doc"
    assert recorder.args is not None
    title, chunks, vectors = recorder.args
    assert title == "My doc"
    assert len(embedder.calls) == 1  # one call; batching is embed_texts' job
    assert embedder.calls[0] == [c.text for c in chunks]
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert len(vectors) == len(chunks) > 1
    assert all(TEXT[c.start : c.end] == c.text for c in chunks)


async def test_embedder_runs_off_the_event_loop_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest_module, "add_document", Recorder())
    embedder = FakeEmbedder()
    await ingest_document(NO_SESSION, "T", TEXT, embed=embedder, settings=SETTINGS)
    assert embedder.thread is not None
    assert embedder.thread != threading.get_ident()


@pytest.mark.parametrize("text", ["", "   ", "\n\n \t\n"])
async def test_blank_text_is_rejected_without_embedding(text: str) -> None:
    embedder = FakeEmbedder()
    with pytest.raises(ValueError, match="empty document"):
        await ingest_document(NO_SESSION, "T", text, embed=embedder, settings=SETTINGS)
    assert embedder.calls == []


async def test_whitespace_only_chunks_are_dropped_and_reindexed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()
    monkeypatch.setattr(ingest_module, "add_document", recorder)
    text = "First sentence." + " " * 100 + "Last one."
    await ingest_document(
        NO_SESSION,
        "T",
        text,
        embed=FakeEmbedder(),
        settings=Settings(chunk_max_chars=20, chunk_overlap=0),
    )
    assert recorder.args is not None
    chunks = recorder.args[1]
    assert all(c.text.strip() for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))


async def test_embedding_error_propagates_and_nothing_is_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()
    monkeypatch.setattr(ingest_module, "add_document", recorder)

    def failing(texts: list[str]) -> EmbeddingResult:
        raise EmbeddingError("boom")

    with pytest.raises(EmbeddingError):
        await ingest_document(NO_SESSION, "T", TEXT, embed=failing, settings=SETTINGS)
    assert recorder.args is None


@pytest.mark.integration
async def test_end_to_end_store_and_search(session: AsyncSession) -> None:
    doc = await ingest_document(session, "Greek", TEXT, embed=FakeEmbedder(), settings=SETTINGS)
    stored = (
        await session.scalars(
            select(Chunk).where(Chunk.document_id == doc.id).order_by(Chunk.index)
        )
    ).all()
    assert len(stored) > 1
    assert all(TEXT[c.start : c.end] == c.text for c in stored)

    hits = await search(session, basis(1), k=1, document_id=doc.id)
    assert hits[0].chunk.index == 1
    assert hits[0].score == pytest.approx(1.0)


@pytest.mark.integration
async def test_failed_embedding_leaves_database_untouched(session: AsyncSession) -> None:
    def failing(texts: list[str]) -> EmbeddingResult:
        raise EmbeddingError("boom")

    with pytest.raises(EmbeddingError):
        await ingest_document(session, "T", TEXT, embed=failing, settings=SETTINGS)
    assert await session.scalar(select(func.count()).select_from(Document)) == 0
