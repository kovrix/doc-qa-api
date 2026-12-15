"""Chunk-level retrieval baseline: is a chunk that contains the answer in the top-k?

Run (DB up and migrated, VOYAGE_API_KEY set; docs from scratch/fetch_docs.py):
    uv run python scratch/retrieval_eval.py --free-tier   # no card on Voyage: paced, ~5 min once
    uv run python scratch/retrieval_eval.py               # card on file: fast
    uv run python scratch/retrieval_eval.py --dry-run     # fake vectors: plumbing + chance level

Embeddings are cached in scratch/.cache/, so a repeat run (other --ks, other code) is free; a
run with different chunk settings re-embeds only the chunks that changed. Everything in the
database happens in a rolled-back transaction. The question set is scratch/retrieval_set.json.
"""

import argparse
import asyncio
from collections import defaultdict
from pathlib import Path

from common import CACHE_PATH, CachedEmbedder, Pacer, fake_vector, load_corpus
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.config import get_settings
from doc_qa_api.db import make_engine
from doc_qa_api.embeddings import EmbeddingResult
from doc_qa_api.evaluation import (
    EvalSet,
    Metrics,
    Question,
    chance_hit_rate,
    compute_metrics,
    first_rank,
    relevant_chunks,
)
from doc_qa_api.repository import search

HERE = Path(__file__).parent


def snippet(text: str, width: int = 100) -> str:
    return " ".join(text.split())[:width]


def doc_lang(stem: str) -> str:
    return stem.rsplit("_", 1)[-1]


def row(label: str, m: Metrics, ks: list[int]) -> str:
    cells = "  ".join(f"{m.hit_at[k]:6.0%}" for k in ks)
    return f"  {label:<26} {m.n:>3}  {cells}  {m.mrr:6.3f}"


async def main(args: argparse.Namespace) -> None:
    ks: list[int] = sorted(args.ks)
    settings = get_settings().model_copy(
        update={
            k: v
            for k, v in (
                ("chunk_max_chars", args.chunk_max_chars),
                ("chunk_overlap", args.overlap),
            )
            if v is not None
        }
    )
    eval_set = EvalSet.model_validate_json(args.set.read_text(encoding="utf-8"))
    print(
        f"model={settings.embedding_model}"
        f" chunk={settings.chunk_max_chars}/{settings.chunk_overlap}"
        f" ef_search={settings.hnsw_ef_search} questions={len(eval_set.questions)}"
        f"{' (DRY RUN: fake vectors)' if args.dry_run else ''}\n"
    )

    pacer = Pacer(pause=21.0 if args.free_tier else 0.0, batch=5 if args.free_tier else 128)
    embedder = CachedEmbedder(pacer, None if args.no_cache else CACHE_PATH)

    def embed_docs(texts: list[str]) -> EmbeddingResult:
        if args.dry_run:
            return EmbeddingResult([fake_vector(t) for t in texts], 0)
        return embedder.embed(texts, "document")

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
            loaded = await load_corpus(session, eval_set.corpus, args.docs, embed_docs, settings)
            stems = loaded.stems
            n_chunks = loaded.n_chunks

            # Gold labels -> relevant chunk indices; fail loudly if a label no longer matches.
            relevant: dict[str, set[int]] = {}
            unmatched: list[Question] = []
            for q in eval_set.questions:
                relevant[q.id] = relevant_chunks(loaded.texts(q.doc), q.gold)
                if not relevant[q.id]:
                    unmatched.append(q)
            if unmatched:
                for q in unmatched:
                    print(f"NO CHUNK CONTAINS THE GOLD TEXT of {q.id}: {q.gold}")
                raise SystemExit(
                    "Fix retrieval_set.json (text changed, or the gold span crosses a chunk "
                    "boundary: use a shorter substring)."
                )

            queries = (
                EmbeddingResult([fake_vector(q.text) for q in eval_set.questions], 0)
                if args.dry_run
                else embedder.embed([q.text for q in eval_set.questions], "query", batch=32)
            )
            if not args.dry_run:
                print(
                    f"embeddings: {embedder.hits} from cache, {embedder.misses} from Voyage "
                    f"({pacer.requests} requests, {pacer.tokens} tokens)\n"
                )

            max_k = ks[-1]
            ranks: dict[str, int | None] = {}
            top1: dict[str, str] = {}
            for q, vector in zip(eval_set.questions, queries.vectors, strict=True):
                hits = await search(session, vector, k=max_k, settings=settings)
                ranked = [(stems[h.chunk.document_id], h.chunk.index) for h in hits]
                good = {(q.doc, i) for i in relevant[q.id]}
                ranks[q.id] = first_rank(ranked, good)
                best = hits[0]
                top1[q.id] = (
                    f"{stems[best.chunk.document_id]}#{best.chunk.index} {best.score:.3f} "
                    f"{snippet(best.chunk.text, 70)}"
                )
        await outer.rollback()
    finally:
        await conn.close()
        await engine.dispose()

    # ---- report ------------------------------------------------------------------------------
    print(f"{'id':<7}{'lang':<5}{'doc':<15}{'rank of 1st relevant chunk':<28}relevant")
    for q in eval_set.questions:
        r = ranks[q.id]
        shown = f"{r}" if r is not None else f"- (not in top {max_k})"
        print(f"{q.id:<7}{q.lang:<5}{q.doc:<15}{shown:<28}{sorted(relevant[q.id])}")

    def metrics_for(items: list[Question]) -> Metrics:
        return compute_metrics([ranks[q.id] for q in items], ks)

    groups: dict[str, list[Question]] = defaultdict(list)
    for q in eval_set.questions:
        groups["ALL"].append(q)
        groups[f"question in {q.lang}"].append(q)
        same = q.lang == doc_lang(q.doc)
        groups["same language" if same else "cross-language"].append(q)
    header = "  ".join(f"hit@{k:<2}" for k in ks)
    print(f"\n  {'':<26} {'n':>3}  {header}     MRR")
    for label in ("ALL", "question in uk", "question in en", "same language", "cross-language"):
        if label in groups:
            print(row(label, metrics_for(groups[label]), ks))

    def chance_at(k: int) -> float:
        rates = [chance_hit_rate(n_chunks, len(relevant[q.id]), k) for q in eval_set.questions]
        return sum(rates) / len(rates)

    chance = "  ".join(f"{chance_at(k):6.0%}" for k in ks)
    print(f"  {'random baseline':<26} {len(eval_set.questions):>3}  {chance}  ({n_chunks} chunks)")

    miss_k = 5 if 5 in ks else ks[-1]
    misses = [q for q in eval_set.questions if (ranks[q.id] or max_k + 1) > miss_k]
    if misses:
        print(f"\nQuestions without a relevant chunk in the top {miss_k}:")
        for q in misses:
            print(
                f"- {q.id} [{q.lang}] {q.text}\n    rank={ranks[q.id]}"
                f"  gold: {snippet(q.gold[0], 90)}\n    top-1 was: {top1[q.id]}"
            )
    print("\nrolled back: database unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", type=Path, default=HERE / "retrieval_set.json")
    parser.add_argument("--docs", type=Path, default=HERE / "docs")
    parser.add_argument("--ks", type=int, nargs="+", default=[1, 3, 5, 8])
    parser.add_argument("--chunk-max-chars", type=int, default=None)
    parser.add_argument("--overlap", type=int, default=None)
    parser.add_argument("--free-tier", action="store_true", help="pace requests for no-card Voyage")
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    asyncio.run(main(parser.parse_args()))
