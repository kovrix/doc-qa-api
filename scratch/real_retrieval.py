"""Retrieval experiment on real articles: PAID Voyage calls (~tens of thousands of tokens).

Run (DB up, schema migrated, VOYAGE_API_KEY set):
    uv run python scratch/real_retrieval.py                 # real Voyage embeddings
    uv run python scratch/real_retrieval.py --free-tier     # no payment method on Voyage (slow)
    uv run python scratch/real_retrieval.py --dry-run       # fake vectors: checks the plumbing only
    uv run python scratch/real_retrieval.py scratch/docs/my_notes.txt other.txt   # your own files

Ingests the files, asks questions in Ukrainian and English (also across languages), prints the
top chunks, then runs EXPLAIN ANALYZE on the search query to see whether HNSW is used.
All DB work happens in a transaction that is rolled back (use --keep to commit).
"""

import argparse
import asyncio
import hashlib
import math
import random
import re
import time
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.config import get_settings
from doc_qa_api.db import make_engine
from doc_qa_api.embeddings import EmbeddingRateLimitError, EmbeddingResult, InputType, embed_texts
from doc_qa_api.ingest import ingest_document
from doc_qa_api.repository import search

DOCS_DIR = Path(__file__).parent / "docs"

# (question, stem of the file that should answer it)
QUESTIONS = [
    ("How does retrieval-augmented generation reduce hallucinations?", "rag_en"),
    ("Що таке RAG і як він поєднує пошук із генерацією тексту?", "rag_en"),  # uk -> en doc
    ("Коли було відкрито перші станції Київського метрополітену?", "kyiv_metro_uk"),
    ("Through which countries does the Dnieper flow?", "dnieper_en"),
    (
        "How long is the Kyiv metro network and how many lines does it have?",
        "kyiv_metro_uk",
    ),  # en->uk
]


def fake_vector(t: str) -> list[float]:
    """Deterministic pseudo-embedding for --dry-run (meaningless similarity)."""
    rng = random.Random(hashlib.sha256(t.encode()).digest())
    v = [rng.gauss(0, 1) for _ in range(get_settings().embedding_dim)]
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


def literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"


def short(line: str) -> str:
    return re.sub(r"'\[[^\]]{40,}\]'", "'[...]'", line)


def snippet(t: str) -> str:
    return " ".join(t.split())[:110]


class Pacer:
    """Voyage without a payment method allows 3 requests/min and 10K tokens/min.

    Sends texts in small batches, at least `pause` seconds apart, and retries once a minute
    after a 429. With pause=0 and a big batch it is just embed_texts.
    """

    def __init__(self, pause: float, batch: int) -> None:
        self.pause, self.batch = pause, batch
        self.last = 0.0
        self.tokens = 0
        self.requests = 0

    def embed(self, texts: list[str], input_type: InputType) -> EmbeddingResult:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch):
            result = self._request(texts[i : i + self.batch], input_type)
            vectors.extend(result.vectors)
        return EmbeddingResult(vectors, 0)

    def _request(self, part: list[str], input_type: InputType) -> EmbeddingResult:
        for attempt in range(4):
            wait = self.last + self.pause - time.monotonic()
            if wait > 0:
                print(f"  ...pausing {wait:.0f}s (rate limit)", flush=True)
                time.sleep(wait)
            try:
                result = embed_texts(part, input_type=input_type)
            except EmbeddingRateLimitError:
                self.last = time.monotonic()
                if attempt == 3:
                    raise
                print("  ...rate limited, waiting 61s and retrying", flush=True)
                time.sleep(61)
                continue
            self.last = time.monotonic()
            self.tokens += result.total_tokens
            self.requests += 1
            return result
        raise AssertionError("unreachable")


async def explain(session: AsyncSession, sql: str, params: Mapping[str, object]) -> list[str]:
    rows = await session.execute(text("explain (analyze, buffers) " + sql), params)
    return [short(r[0]) for r in rows]


async def top_ids(session: AsyncSession, sql: str, params: Mapping[str, object]) -> list[int]:
    return [r[0] for r in await session.execute(text(sql), params)]


async def main(files: list[Path], max_chars: int, dry_run: bool, keep: bool, pacer: Pacer) -> None:
    s = get_settings()
    print(
        f"model={s.embedding_model} dim={s.embedding_dim} chunk={s.chunk_max_chars}/"
        f"{s.chunk_overlap} {'(DRY RUN: fake vectors)' if dry_run else ''}\n"
    )

    def embed_docs(texts: list[str]) -> EmbeddingResult:
        if dry_run:
            return EmbeddingResult([fake_vector(t) for t in texts], 0)
        return pacer.embed(texts, "document")

    engine = make_engine()
    try:
        conn = await engine.connect()
    except OSError as exc:
        raise SystemExit(
            f"Cannot reach Postgres ({exc.__class__.__name__}). Start it with:\n"
            "  docker compose up -d && uv run alembic upgrade head"
        ) from exc
    try:
        outer = await conn.begin()
        async with AsyncSession(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as session:
            ids: dict[str, int] = {}
            titles: dict[int, str] = {}
            for path in files:
                body = path.read_text(encoding="utf-8")[:max_chars]
                doc = await ingest_document(session, path.stem, body, embed=embed_docs)
                ids[path.stem] = doc.id
                titles[doc.id] = path.stem
                n = len(doc.chunks)
                print(f"ingested {path.stem:<18} {len(body):>6} chars -> {n:>3} chunks")
            print(f"voyage: {pacer.requests} requests, {pacer.tokens} tokens for documents\n")
            await session.execute(text("analyze chunks"))  # fresh stats for the planner

            qvecs = (
                [fake_vector(q) for q, _ in QUESTIONS]
                if dry_run
                else pacer.embed([q for q, _ in QUESTIONS], "query").vectors
            )

            if not dry_run:
                print(f"voyage totals: {pacer.requests} requests, {pacer.tokens} tokens\n")
            hits_ok = 0
            for (question, expected), qv in zip(QUESTIONS, qvecs, strict=True):
                hits = await search(session, qv, k=3)
                top_doc = titles[hits[0].chunk.document_id]
                hits_ok += top_doc == expected
                gap = hits[0].score - hits[1].score
                print(
                    f"Q: {question}\n   expected: {expected} | top-1 doc: {top_doc} "
                    f"{'OK' if top_doc == expected else 'MISS'} | gap 1st-2nd: {gap:.3f}"
                )
                for h in hits:
                    print(
                        f"   {h.score:.3f}  {titles[h.chunk.document_id]}#{h.chunk.index:<3} "
                        f"{snippet(h.chunk.text)}"
                    )
                print()
            print(f"top-1 document correct: {hits_ok}/{len(QUESTIONS)}\n")

            # ---- EXPLAIN ANALYZE -------------------------------------------------------------
            q = literal(qvecs[0])
            plain = "select id from chunks order by embedding <=> cast(:q as vector) limit 5"
            flt = (
                "select id from chunks where document_id = :d "
                "order by embedding <=> cast(:q as vector) limit 5"
            )
            n_chunks = (await session.execute(text("select count(*) from chunks"))).scalar_one()
            print(f"=== EXPLAIN ANALYZE on {n_chunks} chunks (question 1) ===")
            for label, sql, params in (
                ("plain", plain, {"q": q}),
                ("filtered by document", flt, {"q": q, "d": ids[QUESTIONS[0][1]]}),
            ):
                for mode in ("default", "enable_seqscan = off"):
                    if mode != "default":
                        await session.execute(text(f"set {mode}"))
                    print(f"\n--- {label}, {mode} ---")
                    print("\n".join(await explain(session, sql, params)))
                    await session.execute(text("reset enable_seqscan"))

            # ---- recall of the approximate index vs the exact scan ---------------------------
            print("\n=== recall@5: HNSW (seqscan off) vs exact (indexscan off) ===")
            total = 0.0
            for (question, _), qv in zip(QUESTIONS, qvecs, strict=True):
                p = {"q": literal(qv)}
                await session.execute(text("set enable_seqscan = off"))
                approx = await top_ids(session, plain, p)
                await session.execute(text("reset enable_seqscan"))
                await session.execute(text("set enable_indexscan = off"))
                exact = await top_ids(session, plain, p)
                await session.execute(text("reset enable_indexscan"))
                r = len(set(approx) & set(exact)) / len(exact)
                total += r
                print(f"  recall@5 = {r:.2f}  {question[:60]}")
            print(f"  mean recall@5 = {total / len(QUESTIONS):.2f}")

        if keep:
            await outer.commit()
            print("\nkept: data committed")
        else:
            await outer.rollback()
            print("\nrolled back: database unchanged")
    finally:
        await conn.close()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--max-chars", type=int, default=30_000, help="per document")
    parser.add_argument("--pause", type=float, default=0.0, help="seconds between Voyage requests")
    parser.add_argument("--batch", type=int, default=None, help="texts per Voyage request")
    parser.add_argument(
        "--free-tier",
        action="store_true",
        help="fit Voyage's no-card limits: --pause 21 --batch 5 --max-chars 8000",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    paths: list[Path] = args.files or sorted(DOCS_DIR.glob("*.txt"))
    if args.free_tier:
        args.pause = args.pause or 21.0
        args.batch = args.batch or 5
        args.max_chars = 8_000 if args.max_chars == 30_000 else args.max_chars
    pacer = Pacer(args.pause, args.batch or get_settings().embedding_batch_size)
    asyncio.run(main(paths, args.max_chars, args.dry_run, args.keep, pacer))
