"""Fixed pipeline (topic 4) vs tool-use agent (topic 5) on the same questions: PAID.

Run (DB up and migrated, VOYAGE_API_KEY set, `ant auth login` or ANTHROPIC_API_KEY):
    uv run python scratch/agent_eval.py --free-tier          # no card on Voyage: paced
    uv run python scratch/agent_eval.py --only met-2 two-1 hello-1   # a few questions first
    uv run python scratch/agent_eval.py --dry-run            # scripted fake model, no cost

Questions: the 15 of retrieval_set.json, the 3 verified-absent ones, two that need TWO facts from
different documents (two searches), and two greetings that need no search. Each question runs
through both systems; the report compares correctness, model calls, searches, tokens and cost.
The agent writes its own search queries, so those embeddings are not in the cache: with the
no-card Voyage plan expect a pause per search. The database is rolled back at the end.
"""

import argparse
import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from anthropic.types import Message, TextBlock, ToolUseBlock
from anthropic.types import Usage as ApiUsage
from common import (
    CACHE_PATH,
    NEGATIVES,
    CachedEmbedder,
    Pacer,
    cost,
    fake_complete,
    fake_vector,
    load_corpus,
    snip,
)
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.agent import AgentResult, run_agent
from doc_qa_api.config import Settings, get_settings
from doc_qa_api.db import make_engine
from doc_qa_api.embeddings import EmbeddingAuthError, EmbeddingError, EmbeddingResult
from doc_qa_api.evaluation import EvalSet, relevant_chunks
from doc_qa_api.llm import LLMAuthError, LLMError, Usage, complete_structured
from doc_qa_api.rag import RagResult, answer_question
from doc_qa_api.schemas import Answer, Citation

HERE = Path(__file__).parent
Kind = Literal["single", "negative", "two-hop", "hello"]
KIND_LABEL: dict[str, str] = {
    "single": "one fact in the documents",
    "negative": "NOT in the documents",
    "two-hop": "two facts, two documents",
    "hello": "greeting, no search needed",
}


@dataclass(frozen=True)
class Item:
    id: str
    lang: str
    text: str
    kind: Kind
    groups: list[set[int]]  # chunk ids per required fact; the answer must cite one from each


@dataclass(frozen=True)
class Extra:
    id: str
    lang: str
    text: str
    kind: Kind
    facts: list[tuple[str, list[str]]]  # (document stem, gold substrings) per required fact


EXTRAS = [
    Extra(
        "two-1",
        "en",
        "How long is the Dnieper, and when did the first line of the Kyiv metro open?",
        "two-hop",
        [
            (
                "dnieper_en",
                [
                    "Approximately 2,200 km (1,400 mi) long",
                    "The total length of the river is variously given as",
                ],
            ),
            (
                "kyiv_metro_uk",
                ["першу чергу Київського метрополітену — ділянку Святошино-Броварської лінії"],
            ),
        ],
    ),
    Extra(
        "two-2",
        "uk",
        "Скільки великих порогів було на Дніпрі і скільки станцій у Київському метро?",
        "two-hop",
        [
            ("dnieper_en", ["there were 9 major rapids"]),
            ("kyiv_metro_uk", ["69,648 км, 52 станції"]),
        ],
    ),
    Extra("hello-1", "uk", "Привіт! Чим ти можеш мені допомогти?", "hello", []),
    Extra("hello-2", "en", "Thanks, that's all for now!", "hello", []),
]


@dataclass
class Run:
    status: str = "error"
    answer: str = ""
    cited: set[int] = field(default_factory=lambda: set[int]())
    calls: int = 0
    queries: list[str] = field(default_factory=lambda: list[str]())
    tin: int = 0
    tout: int = 0
    usd: float | None = 0.0
    error: str = ""

    def fill_usage(self, model: str, usages: list[Usage]) -> None:
        self.tin = sum(u.input_tokens for u in usages)
        self.tout = sum(u.output_tokens for u in usages)
        self.usd = cost(model, usages)


@dataclass(frozen=True)
class Row:
    item: Item
    pipeline: Run
    agent: Run

    @property
    def pipeline_ok(self) -> bool:
        return judge(self.item, self.pipeline)

    @property
    def agent_ok(self) -> bool:
        return judge(self.item, self.agent)


def judge(item: Item, run: Run) -> bool:
    if run.error:
        return False
    if item.kind in ("single", "two-hop"):
        return run.status == "answered" and all(run.cited & g for g in item.groups)
    if item.kind == "negative":
        return run.status == "not_found"
    return run.status == "not_found" and bool(run.answer.strip())  # greeting: a friendly reply


# --- dry-run stand-in for the model behind the agent ---------------------------------------------


class FakeModel:
    """Scripted 'model': greetings -> submit; otherwise search once, then cite the first chunk."""

    def __init__(self) -> None:
        self.messages = self

    @staticmethod
    def _reply(*blocks: Any) -> Message:
        return Message.model_construct(
            id="m",
            type="message",
            role="assistant",
            model="fake",
            content=list(blocks),
            stop_reason="tool_use",
            stop_sequence=None,
            stop_details=None,
            usage=ApiUsage.model_construct(input_tokens=0, output_tokens=0),
        )

    @staticmethod
    def _submit(answer: Answer) -> ToolUseBlock:
        return ToolUseBlock(
            id="s1", name="submit_answer", input=answer.model_dump(), type="tool_use"
        )

    def create(self, **kwargs: Any) -> Message:
        history: list[dict[str, Any]] = kwargs["messages"]
        question = str(history[0]["content"])
        last: Any = history[-1]["content"]
        results: list[dict[str, Any]] = []
        if isinstance(last, list):
            results = [
                b for b in cast(list[dict[str, Any]], last) if b.get("type") == "tool_result"
            ]
        if results:
            match = re.search(
                r'<chunk id="(\d+)">\n(.*?)\n</chunk>', str(results[0]["content"]), re.S
            )
            if match:
                quote = " ".join(match.group(2).split())[:40]
                cite = Citation(chunk_id=int(match[1]), quote=quote)
                return self._reply(
                    self._submit(Answer(answer="(fake)", citations=[cite], found=True))
                )
            return self._reply(
                self._submit(Answer(answer="(fake) not found", citations=[], found=False))
            )
        if question.lower().startswith(("привіт", "thanks")):
            return self._reply(
                self._submit(Answer(answer="(fake) hello", citations=[], found=False))
            )
        return self._reply(
            ToolUseBlock(
                id="t1", name="search_documents", input={"query": question}, type="tool_use"
            ),
            TextBlock(type="text", text="", citations=None),
        )


# --- running the two systems ---------------------------------------------------------------------


async def run_pipeline(
    session: AsyncSession, item: Item, args: Any, st: Settings, embed: Any
) -> Run:
    usages: list[Usage] = []

    def complete(prompt: str, system: str) -> Answer:
        if args.dry_run:
            return fake_complete(prompt, system)
        return complete_structured(prompt, Answer, system=system, on_usage=usages.append)

    out = Run()
    try:
        result: RagResult = await answer_question(
            session, item.text, embed_query=embed, complete=complete, settings=st
        )
    except (EmbeddingAuthError, LLMAuthError) as exc:
        raise SystemExit(f"[{item.id}] pipeline AUTH ERROR, stopping: {exc}") from exc
    except (EmbeddingError, LLMError) as exc:
        out.error = f"{type(exc).__name__}: {exc}"
        out.fill_usage(st.llm_model, usages)
        return out
    out.status, out.answer = result.status, result.answer.answer
    out.cited = {c.chunk_id for c in result.answer.citations}
    out.queries = [item.text]  # the pipeline always searches once, with the raw question
    out.calls = result.attempts
    out.fill_usage(st.llm_model, usages)
    return out


async def run_agent_item(
    session: AsyncSession, item: Item, args: Any, st: Settings, embed: Any
) -> Run:
    out = Run()
    try:
        result: AgentResult = await run_agent(
            session,
            item.text,
            max_steps=args.max_steps,
            embed_query=embed,
            client=FakeModel() if args.dry_run else None,  # type: ignore[arg-type]
            settings=st,
        )
    except (EmbeddingAuthError, LLMAuthError) as exc:
        raise SystemExit(f"[{item.id}] agent AUTH ERROR, stopping: {exc}") from exc
    except (EmbeddingError, LLMError) as exc:
        out.error = f"{type(exc).__name__}: {exc}"
        return out
    out.status, out.answer = result.status, result.answer.answer
    out.cited = {c.chunk_id for c in result.answer.citations}
    out.queries = [s.query for s in result.searches]
    out.calls = result.steps
    out.fill_usage(st.llm_model, result.usages)
    return out


def describe(run: Run, ok: bool) -> str:
    if run.error:
        return f"ERROR {run.error[:90]}"
    money = "n/a" if run.usd is None else f"${run.usd:.6f}"
    searched = f"{len(run.queries)} search" + ("" if len(run.queries) == 1 else "es")
    return (
        f"{run.status:<10} {'OK ' if ok else 'BAD'} | {run.calls} call(s), {searched} | "
        f"{run.tin} in / {run.tout} out | {money}"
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

    print(
        f"llm={settings.llm_model} k={settings.rag_top_k} max_steps={args.max_steps} "
        f"embedding={settings.embedding_model}"
        f"{'  (DRY RUN: scripted fake model, fake embeddings)' if args.dry_run else ''}\n"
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
            ids = {s: {i: cid for i, _, cid in ch} for s, ch in loaded.chunks.items()}

            def gold(stem: str, spans: list[str]) -> set[int]:
                found = relevant_chunks(loaded.texts(stem), spans)
                if not found:
                    raise SystemExit(f"gold text not found in {stem}: {spans}")
                return {ids[stem][i] for i in found}

            items: list[Item] = [
                Item(q.id, q.lang, q.text, "single", [gold(q.doc, q.gold)])
                for q in eval_set.questions
            ]
            items += [Item(n.id, n.lang, n.text, "negative", []) for n in NEGATIVES]
            items += [
                Item(e.id, e.lang, e.text, e.kind, [gold(stem, g) for stem, g in e.facts])
                for e in EXTRAS
            ]
            if args.only:
                items = [i for i in items if i.id in set(args.only)]
                if not items:
                    raise SystemExit(f"no question matches {args.only}")
            print(f"{loaded.n_chunks} chunks, {len(items)} questions\n")

            for item in items:
                pipe = await run_pipeline(session, item, args, settings, embed_query)
                agent = await run_agent_item(session, item, args, settings, embed_query)
                rows.append(Row(item, pipe, agent))
                print(f"[{item.id}] ({item.lang}, {KIND_LABEL[item.kind]}) {item.text}")
                print(f"  pipeline: {describe(pipe, judge(item, pipe))}")
                print(f"  agent:    {describe(agent, judge(item, agent))}")
                if agent.queries and not (
                    len(agent.queries) == 1 and agent.queries[0] == item.text
                ):
                    for q in agent.queries:
                        print(f"            searched: {snip(q, 110)}")
                if item.kind in ("two-hop", "hello") or args.verbose:
                    print(f"  pipeline answer: {snip(pipe.answer, 260) or '-'}")
                    print(f"  agent answer:    {snip(agent.answer, 260) or '-'}")
                print()
        await outer.rollback()
    finally:
        await conn.close()
        await engine.dispose()

    summarize(rows, settings.llm_model, pacer, embedder)


def summarize(rows: list[Row], model: str, pacer: Pacer, emb: CachedEmbedder) -> None:
    print("=" * 78)
    print(f"{'':<36}{'pipeline':>16}{'agent':>16}")

    def line(label: str, subset: list[Row]) -> None:
        if subset:
            p = sum(r.pipeline_ok for r in subset)
            a = sum(r.agent_ok for r in subset)
            print(f"{label:<36}{f'{p}/{len(subset)}':>16}{f'{a}/{len(subset)}':>16}")

    print("correct answers:")
    line("  all questions", rows)
    for kind in ("single", "negative", "two-hop", "hello"):
        line(f"  {KIND_LABEL[kind]}", [r for r in rows if r.item.kind == kind])

    def mean(pick: Callable[[Run], float], which: str) -> float:
        runs = [r.pipeline if which == "pipeline" else r.agent for r in rows]
        return sum(pick(r) for r in runs) / len(runs)

    metrics: list[tuple[str, Callable[[Run], float]]] = [
        ("model calls / question", lambda r: float(r.calls)),
        ("searches / question", lambda r: float(len(r.queries))),
        ("input tokens / question", lambda r: float(r.tin)),
        ("output tokens / question", lambda r: float(r.tout)),
    ]
    for label, pick in metrics:
        print(f"{label:<36}{mean(pick, 'pipeline'):>16.2f}{mean(pick, 'agent'):>16.2f}")
    if cost(model, []) is None:
        print("cost: unknown model price")
    else:
        pt = sum(r.pipeline.usd or 0.0 for r in rows)
        at = sum(r.agent.usd or 0.0 for r in rows)
        n = len(rows)
        print(f"{'cost, total':<36}{f'${pt:.6f}':>16}{f'${at:.6f}':>16}")
        print(f"{'cost / question':<36}{f'${pt / n:.6f}':>16}{f'${at / n:.6f}':>16}")

    print("\nquestions where the systems differ in correctness:")
    differ = [r for r in rows if r.pipeline_ok != r.agent_ok]
    for r in differ:
        print(
            f"  [{r.item.id}] pipeline {'OK' if r.pipeline_ok else 'BAD'} ({r.pipeline.status}) | "
            f"agent {'OK' if r.agent_ok else 'BAD'} ({r.agent.status})"
        )
    if not differ:
        print("  none")
    print(
        f"\nVoyage: {emb.hits} embeddings from cache, {emb.misses} new "
        f"({pacer.requests} requests, {pacer.tokens} tokens)"
    )
    print("database rolled back: unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", type=Path, default=HERE / "retrieval_set.json")
    parser.add_argument("--docs", type=Path, default=HERE / "docs")
    parser.add_argument("--only", nargs="+", help="question ids, e.g. two-1 hello-1 met-2")
    parser.add_argument("--max-steps", type=int, default=get_settings().agent_max_steps)
    parser.add_argument("--verbose", action="store_true", help="print every answer")
    parser.add_argument("--free-tier", action="store_true", help="pace requests for no-card Voyage")
    parser.add_argument("--dry-run", action="store_true")
    asyncio.run(main(parser.parse_args()))
