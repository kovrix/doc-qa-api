"""Ingestion pipeline: split_text -> embed (document vectors) -> add_document."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.chunking import split_text
from doc_qa_api.config import Settings, get_settings
from doc_qa_api.embeddings import EmbeddingResult, embed_texts
from doc_qa_api.models import Document
from doc_qa_api.repository import add_document

# Texts in, vectors out (same order). Blocking, like embed_texts; tests pass a fake.
Embedder = Callable[[list[str]], EmbeddingResult]

_embed_documents: Embedder = partial(embed_texts, input_type="document")


async def ingest_document(
    session: AsyncSession,
    title: str,
    text: str,
    *,
    embed: Embedder = _embed_documents,
    settings: Settings | None = None,
) -> Document:
    """Chunk `text`, embed the chunks and store everything. The caller commits.

    Embedding runs before anything touches the database, so a failed embedding request leaves
    no partial document behind. `embed` is blocking (the Voyage client is synchronous), so it
    runs in a worker thread to keep the event loop free.
    """
    if not text.strip():
        raise ValueError("Cannot ingest an empty document")
    settings = settings or get_settings()

    chunks = split_text(text, max_chars=settings.chunk_max_chars, overlap=settings.chunk_overlap)
    # A whitespace-only chunk (e.g. a long run of blank lines) carries nothing to embed.
    chunks = [c for c in chunks if c.text.strip()]
    chunks = [replace(c, index=i) for i, c in enumerate(chunks)]

    result = await asyncio.to_thread(embed, [c.text for c in chunks])
    return await add_document(session, title, chunks, result.vectors)
