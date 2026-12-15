"""End-to-end RAG on real services: PAID Voyage (queries) + Claude (answers).

Run (DB up and migrated, VOYAGE_API_KEY set, `ant auth login` or ANTHROPIC_API_KEY):
    uv run python scratch/rag_eval.py --free-tier        # no card on Voyage: paced
    uv run python scratch/rag_eval.py --only met-2 neg-1 # a couple of questions first
    uv run python scratch/rag_eval.py --dry-run          # fake embeddings + fake LLM, no cost

Asks the 15 questions of retrieval_set.json plus 3 questions whose answer is NOT in the documents
(checked against the corpus text at start-up). For each one it prints the answer, the citations,
whether verification passed and what the Claude calls cost. Document and query embeddings come
from the same on-disk cache as retrieval_eval.py, so after that script the Voyage part is free.
Everything in the database is rolled back at the end.
"""

import argparse
import asyncio
import re
from dataclasses import dataclass
from pathlib import Path

from common import CACHE_PATH, CachedEmbedder, Pacer, fake_vector, load_corpus
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.config import get_settings
from doc_qa_api.db import make_engine
from doc_qa_api.embeddings import EmbeddingAuthError, EmbeddingError, EmbeddingResult
from doc_qa_api.evaluation import EvalSet, Question, relevant_chunks
from doc_qa_api.llm import LLMAuthError, LLMError, Usage, complete_structured
from doc_qa_api.rag import RagResult, answer_question
from doc_qa_api.schemas import Answer, Citation

HERE = Path(__file__).parent

# $ per 1M tokens (input, output). Source: Anthropic price list for these model ids.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


@dataclass(frozen=True)
class Negative:
    id: str
    lang: str
    text: str
    absent: str  # regex that must NOT match the corpus: proves the answer is really absent


NEGATIVES = [
    Negative("neg-1", "en", "Who painted the Mona Lisa?", r"Mona|Leonardo|Мона|Леонардо"),
    Negative(
        "neg-2",
        "uk",
        "Яка максимальна швидкість руху поїздів Київського метро?",
        r"км/год|швидкість руху|максимальна швидк",
    ),
    Negative(
        "neg-3",
        "en",
        "What is the population of the city of Kherson?",
        r"inhabitants|residents|population of",
    ),
]


@dataclass
class Row:
    id: str
    neg: bool
    status: str
    usages: list[Usage]
    gold_in_prompt: bool = False
    cites_gold: bool = False


def cost(model: str, usages: list[Usage]) -> float | None:
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    tin = sum(u.input_tokens for u in usages)
    tout = sum(u.output_tokens for u in usages)
    return (tin * price_in + tout * price_out) / 1e6


def snip(text: str, width: int) -> str:
    one = " ".join(text.split())
    return one if len(one) <= width else one[: width - 1] + "…"


def fake_complete(prompt: str, system: str) -> Answer:
    """--dry-run stand-in for Claude: quotes the start of the first chunk it is given."""
    if any(n.text in prompt for n in NEGATIVES):
        return Answer(answer="The documents do not contain this.", citations=[], found=False)
    match = re.search(r'<chunk id="(\d+)">\n(.*?)\n</chunk>', prompt, re.S)
    assert match
    quote = " ".join(match.group(2).split())[:40]
    return Answer(
        answer="(fake answer)",
        found=True,
        citations=[Citation(chunk_id=int(match[1]), quote=quote)],
    )


async def main(args: argparse.Namespace) -> None:
    settings = get_settings()
    eval_set = EvalSet.model_validate_json(args.set.read_text(encoding="utf-8"))
    pacer = Pacer(pause=21.0 if args.free_tier else 0.0, batch=5 if args.free_tier else 128)
    embedder = CachedEmbedder(pacer, CACHE_PATH)

    def embed_docs(texts: list[str]) -> EmbeddingResult:
        if args.dry_run:
            return EmbeddingResult([fake_vector(t) for t in texts], 0)
        return embedder.embed(texts, "document")

    def embed_query(text: str) -> list[float]:
        if args.dry_run:
            return fake_vector(text)
        return embedder.embed([text], "query").vectors[0]

    positives = list(eval_set.questions)
    asked: list[Question | Negative] = [*positives, *NEGATIVES]
    if args.only:
        asked = [q for q in asked if q.id in set(args.only)]
        if not asked:
            raise SystemExit(f"no question matches {args.only}")
    k = args.k or settings.rag_top_k
    print(
        f"llm={settings.llm_model} max_tokens={settings.llm_max_tokens} k={k} "
        f"embedding={settings.embedding_model}"
        f"{'  (DRY RUN: fake embeddings, fake LLM)' if args.dry_run else ''}\n"
    )

    engine = make_engine()
    try:
        conn = await engine.connect()
    except OSError as exc:
        raise SystemExit(
            f"Cannot reach Postgres ({exc.__class__.__name__}). Start it with:\n"
            "  docker compose up -d && uv run alembic upgrade head"
        ) from exc

    rows: list[Row] = []
    try:
        outer = await conn.begin()
        async with AsyncSession(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as session:
            loaded = await load_corpus(session, eval_set.corpus, args.docs, embed_docs, settings)
            corpus_text = "\n".join(t for stem in loaded.chunks for _, t, _ in loaded.chunks[stem])
            for n in NEGATIVES:
                if re.search(n.absent, corpus_text):
                    raise SystemExit(f"{n.id} is not really absent from the corpus: /{n.absent}/")
            print(f"{loaded.n_chunks} chunks; negatives verified absent from the corpus text\n")

            gold_ids: dict[str, set[int]] = {}
            for p in positives:
                indices = relevant_chunks(loaded.texts(p.doc), p.gold)
                gold_ids[p.id] = {cid for i, _, cid in loaded.chunks[p.doc] if i in indices}
            where = {cid: f"{stem}#{i}" for stem, ch in loaded.chunks.items() for i, _, cid in ch}

            for q in asked:
                is_neg = isinstance(q, Negative)
                usages: list[Usage] = []

                def complete(prompt: str, system: str, sink: list[Usage] = usages) -> Answer:
                    if args.dry_run:
                        return fake_complete(prompt, system)
                    return complete_structured(prompt, Answer, system=system, on_usage=sink.append)

                header = f"[{q.id}] ({q.lang}) {q.text}"
                try:
                    result: RagResult = await answer_question(
                        session,
                        q.text,
                        embed_query=embed_query,
                        complete=complete,
                        k=k,
                        settings=settings,
                    )
                except (EmbeddingAuthError, LLMAuthError) as exc:
                    raise SystemExit(f"{header}\n  AUTH ERROR, stopping: {exc}") from exc
                except (EmbeddingError, LLMError) as exc:
                    print(f"{header}\n  ERROR {type(exc).__name__}: {exc}\n")
                    rows.append(Row(q.id, is_neg, "error", usages))
                    continue

                gold: set[int] = set() if is_neg else gold_ids[q.id]
                shown = {h.chunk.id for h in result.hits}
                cited = {c.chunk_id for c in result.answer.citations}
                price = cost(settings.llm_model, usages)
                tin, tout = (
                    sum(u.input_tokens for u in usages),
                    sum(u.output_tokens for u in usages),
                )

                print(header)
                if is_neg:
                    print("  expected: NOT in the documents")
                else:
                    print(f"  expected gold: {snip(q.gold[0], 100)}")
                top = result.hits[0] if result.hits else None
                top_line = f"{where[top.chunk.id]} {top.score:.3f}" if top else "nothing retrieved"
                in_prompt = "n/a" if is_neg else ("yes" if gold & shown else "NO")
                print(f"  retrieval: top-1 {top_line} | gold chunk in the prompt: {in_prompt}")
                print(f"  status: {result.status} (LLM attempts: {result.attempts})")
                if result.status == "unverified":
                    print("  verification: FAILED, answer withheld")
                    for problem in result.problems:
                        print(f"    - {problem}")
                    if result.rejected:
                        print(f"    rejected draft: {snip(result.rejected.answer, 140)}")
                else:
                    note = "OK" if result.answer.found else "OK (no citations needed)"
                    print(f"  verification: {note}")
                    print(f"  answer: {snip(result.answer.answer, 400)}")
                    for c in result.answer.citations:
                        mark = "" if is_neg else (" [gold chunk]" if c.chunk_id in gold else "")
                        print(f'  cite: {where.get(c.chunk_id, "?")} "{snip(c.quote, 110)}"{mark}')
                money = "n/a" if price is None else f"${price:.6f}"
                print(f"  cost: {len(usages)} call(s), {tin} in / {tout} out tokens = {money}\n")
                rows.append(
                    Row(
                        q.id,
                        is_neg,
                        result.status,
                        usages,
                        gold_in_prompt=bool(gold & shown),
                        cites_gold=bool(gold & cited),
                    )
                )
        await outer.rollback()
    finally:
        await conn.close()
        await engine.dispose()

    summarize(rows, settings.llm_model, pacer, embedder)


def summarize(rows: list[Row], model: str, pacer: Pacer, embedder: CachedEmbedder) -> None:
    def count(neg: bool, status: str) -> int:
        return sum(1 for r in rows if r.neg is neg and r.status == status)

    positives = [r for r in rows if not r.neg]
    negatives = [r for r in rows if r.neg]
    print("=" * 78)
    if positives:
        n = len(positives)
        print(f"Questions WITH an answer in the documents ({n}):")
        print(
            f"  answered {count(False, 'answered')} | not_found {count(False, 'not_found')} | "
            f"unverified {count(False, 'unverified')} | error {count(False, 'error')}"
        )
        print(
            f"  gold chunk reached the prompt: {sum(r.gold_in_prompt for r in positives)}/{n} | "
            f"answer cites a gold chunk: {sum(r.cites_gold for r in positives)}/{n}"
        )
    if negatives:
        print(f"Questions WITHOUT an answer in the documents ({len(negatives)}):")
        print(
            f"  correctly not_found {count(True, 'not_found')} | "
            f"HALLUCINATED (answered) {count(True, 'answered')} | "
            f"unverified {count(True, 'unverified')} | error {count(True, 'error')}"
        )
    usages = [u for r in rows for u in r.usages]
    total = cost(model, usages)
    tin, tout = sum(u.input_tokens for u in usages), sum(u.output_tokens for u in usages)
    money = "n/a (unknown model)" if total is None else f"${total:.6f}"
    print(f"Claude ({model}): {len(usages)} calls, {tin} in / {tout} out tokens = {money}")
    if total is not None and rows:
        print(f"  average per question: ${total / len(rows):.6f}")
    print(
        f"Voyage: {embedder.hits} embeddings from cache, {embedder.misses} new "
        f"({pacer.requests} requests, {pacer.tokens} tokens)"
    )
    print("database rolled back: unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", type=Path, default=HERE / "retrieval_set.json")
    parser.add_argument("--docs", type=Path, default=HERE / "docs")
    parser.add_argument(
        "--k", type=int, default=None, help="chunks in the prompt (default: settings)"
    )
    parser.add_argument("--only", nargs="+", help="question ids, e.g. met-2 neg-1")
    parser.add_argument("--free-tier", action="store_true", help="pace requests for no-card Voyage")
    parser.add_argument("--dry-run", action="store_true")
    asyncio.run(main(parser.parse_args()))
