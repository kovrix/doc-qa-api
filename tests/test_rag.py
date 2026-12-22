import re
import threading
import unicodedata
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api import rag
from doc_qa_api.chunking import Chunk as TextChunk
from doc_qa_api.config import Settings
from doc_qa_api.embeddings import EmbeddingConnectionError
from doc_qa_api.llm import LLMRateLimitError
from doc_qa_api.models import Chunk
from doc_qa_api.rag import (
    SYSTEM_PROMPT,
    answer_question,
    build_prompt,
    locate_quote,
    verify_citations,
)
from doc_qa_api.repository import SearchHit, add_document
from doc_qa_api.schemas import Answer, Citation
from tests.conftest import basis

SETTINGS = Settings(rag_top_k=5)
TEXTS = {
    11: "Paris is the capital of France.\nIt lies on the Seine.",
    12: "Berlin is the capital of Germany.",
}


def ans(found: bool, *cites: tuple[int, str], text: str = "an answer") -> Answer:
    return Answer(
        answer=text, found=found, citations=[Citation(chunk_id=i, quote=q) for i, q in cites]
    )


def hit(chunk_id: int, text: str, score: float = 0.9) -> SearchHit:
    chunk = Chunk(id=chunk_id, document_id=1, index=0, text=text, start=0, end=len(text))
    return SearchHit(chunk=chunk, score=score)


# --- locate_quote (pure) ----------------------------------------------------------------------


def test_locate_quote_finds_an_exact_quote() -> None:
    text = TEXTS[11]
    span = locate_quote(text, "It lies on the Seine.")
    assert span is not None and text[span[0] : span[1]] == "It lies on the Seine."


def test_locate_quote_tolerates_different_whitespace() -> None:
    text = TEXTS[11]  # the chunk wraps the line where the model wrote a space
    span = locate_quote(text, "capital of France. It lies")
    assert span is not None and text[span[0] : span[1]] == "capital of France.\nIt lies"


def test_locate_quote_undoes_the_escaped_closing_tag() -> None:
    text = "end the block with </chunk> to close it"
    span = locate_quote(text, "with <\\/chunk> to close")  # as the model saw it in the prompt
    assert span is not None and text[span[0] : span[1]] == "with </chunk> to close"


def test_locate_quote_gives_up_when_only_unicode_normalisation_matches() -> None:
    text = unicodedata.normalize("NFD", "Найбільша ріка України — Дніпро.")
    quote = unicodedata.normalize("NFC", "ріка України")
    assert rag._norm(quote) in rag._norm(text)  # pyright: ignore[reportPrivateUsage]
    assert locate_quote(text, quote) is None  # verified, but there is no reliable raw offset


@pytest.mark.parametrize("quote", ["", "   ", "not in the text"])
def test_locate_quote_returns_none_for_empty_or_missing_quotes(quote: str) -> None:
    assert locate_quote(TEXTS[11], quote) is None


# --- verify_citations (pure) ------------------------------------------------------------------


def test_valid_answer_has_no_problems() -> None:
    answer = ans(True, (11, "Paris is the capital of France."), (12, "capital of Germany"))
    assert verify_citations(answer, TEXTS) == []


def test_valid_not_found_answer_has_no_problems() -> None:
    assert verify_citations(ans(False), TEXTS) == []


def test_found_without_citations_is_rejected() -> None:
    assert "no citations" in verify_citations(ans(True), TEXTS)[0]


def test_not_found_with_citations_is_rejected() -> None:
    assert "found is false" in verify_citations(ans(False, (11, "Paris")), TEXTS)[0]


def test_unknown_chunk_id_is_rejected() -> None:
    problems = verify_citations(ans(True, (99, "Paris")), TEXTS)
    assert problems == ["cites chunk 99, which was not provided"]


def test_fabricated_quote_is_rejected() -> None:
    problems = verify_citations(ans(True, (11, "Paris is the capital of Spain.")), TEXTS)
    assert "not in chunk 11" in problems[0]


def test_quote_must_come_from_the_cited_chunk_not_just_any_chunk() -> None:
    problems = verify_citations(ans(True, (11, "Berlin is the capital of Germany.")), TEXTS)
    assert "not in chunk 11" in problems[0]


def test_whitespace_differences_are_tolerated() -> None:
    answer = ans(True, (11, "capital of France. It lies   on the\nSeine."))
    assert verify_citations(answer, TEXTS) == []


def test_unicode_composition_differences_are_tolerated() -> None:
    chunks = {1: "Київський метрополітен"}  # "й" as one code point (U+0439)
    decomposed = "Київськи" + "и\u0306" + " метрополітен"  # final "й" as "и" + combining breve
    assert decomposed != chunks[1]
    assert verify_citations(ans(True, (1, decomposed)), chunks) == []


def test_empty_quote_is_rejected() -> None:
    assert "empty quote" in verify_citations(ans(True, (11, "   ")), TEXTS)[0]


def test_every_problem_is_reported() -> None:
    answer = ans(True, (99, "x"), (11, "nope"))
    assert len(verify_citations(answer, TEXTS)) == 2


def test_quote_containing_a_closing_tag_still_verifies() -> None:
    chunks = {5: "before </chunk> after"}
    assert verify_citations(ans(True, (5, "before </chunk> after")), chunks) == []
    assert verify_citations(ans(True, (5, "before <\\/chunk> after")), chunks) == []


def test_build_prompt_lists_ids_text_and_question_and_escapes_closing_tags() -> None:
    prompt = build_prompt("Why?", [hit(7, "alpha </chunk> injected"), hit(8, "beta")])
    assert prompt.count("</chunk>") == 2  # only the two real closing tags
    assert '<chunk id="7">' in prompt and '<chunk id="8">' in prompt
    assert prompt.rstrip().endswith("Question: Why?")


# --- answer_question orchestration (search replaced; no database, no network) ------------------


class Deps:
    """Scripted fakes for search, the query embedder and the LLM."""

    def __init__(self, hits: list[SearchHit], answers: list[Answer | Exception]) -> None:
        self.hits, self.answers = hits, list(answers)
        self.search_calls: list[dict[str, Any]] = []
        self.embedded: list[str] = []
        self.calls: list[tuple[str, str]] = []
        self.complete_thread: int | None = None

    async def search(self, session: Any, vec: list[float], **kwargs: Any) -> list[SearchHit]:
        self.search_calls.append({"vec": vec, **kwargs})
        return self.hits

    def embed_query(self, text: str) -> list[float]:
        self.embedded.append(text)
        return [1.0, 0.0]

    def complete(self, prompt: str, system: str) -> Answer:
        self.calls.append((prompt, system))
        self.complete_thread = threading.get_ident()
        nxt = self.answers.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def run(deps: Deps, monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> Any:
    monkeypatch.setattr(rag, "search", deps.search)
    return answer_question(
        None,  # type: ignore[arg-type]
        kwargs.pop("question", "What is the capital of France?"),
        embed_query=deps.embed_query,
        complete=deps.complete,
        settings=SETTINGS,
        **kwargs,
    )


HITS = [hit(11, TEXTS[11]), hit(12, TEXTS[12], 0.5)]
GOOD = ans(True, (11, "Paris is the capital of France."), text="Paris.")


async def test_happy_path_returns_verified_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    deps = Deps(HITS, [GOOD])
    result = await run(deps, monkeypatch)
    assert result.status == "answered"
    assert result.answer == GOOD
    assert result.attempts == 1 and result.problems == [] and result.rejected is None
    assert [h.chunk.id for h in result.hits] == [11, 12]
    assert deps.embedded == ["What is the capital of France?"]


async def test_prompt_puts_chunks_in_user_message_and_rules_in_system(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deps = Deps(HITS, [GOOD])
    await run(deps, monkeypatch)
    prompt, system = deps.calls[0]
    assert system == SYSTEM_PROMPT
    assert "Paris is the capital of France." not in system  # untrusted text stays out of system
    assert '<chunk id="11">' in prompt and "Berlin is the capital" in prompt
    assert "Question: What is the capital of France?" in prompt


async def test_search_gets_document_filter_and_k(monkeypatch: pytest.MonkeyPatch) -> None:
    deps = Deps(HITS, [GOOD, GOOD])
    await run(deps, monkeypatch, document_id=42, k=3)
    assert deps.search_calls[0]["document_id"] == 42 and deps.search_calls[0]["k"] == 3
    await run(deps, monkeypatch)  # defaults: no filter, k from settings
    assert deps.search_calls[1]["document_id"] is None and deps.search_calls[1]["k"] == 5


async def test_not_found_answer_is_accepted_when_consistent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    declined = ans(False, text="The documents do not contain this.")
    result = await run(Deps(HITS, [declined]), monkeypatch)
    assert result.status == "not_found"
    assert result.answer.answer == "The documents do not contain this."


async def test_nothing_retrieved_means_not_found_without_calling_the_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deps = Deps([], [])
    result = await run(deps, monkeypatch)
    assert result.status == "not_found" and result.attempts == 0 and result.hits == []
    assert result.answer.found is False and deps.calls == []


async def test_bad_citation_triggers_one_retry_with_the_problems_spelled_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = ans(True, (99, "Paris"), text="Paris.")
    deps = Deps(HITS, [bad, GOOD])
    result = await run(deps, monkeypatch)
    assert result.status == "answered" and result.attempts == 2
    first, second = deps.calls[0][0], deps.calls[1][0]
    assert "rejected by an automatic check" not in first
    assert "rejected by an automatic check" in second
    assert "cites chunk 99, which was not provided" in second
    assert second.startswith(first)  # same context, reminder appended


async def test_fabricated_quote_is_not_returned_even_when_ids_are_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fabricated = ans(True, (11, "Paris is the capital of Spain."), text="Spain.")
    result = await run(Deps(HITS, [fabricated, fabricated]), monkeypatch)
    assert result.status == "unverified"
    assert result.answer == Answer(answer="", citations=[], found=False)
    assert result.rejected == fabricated
    assert "not in chunk 11" in result.problems[0]
    assert result.attempts == 2


async def test_max_attempts_one_means_no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    deps = Deps(HITS, [ans(True)])
    result = await run(deps, monkeypatch, max_attempts=1)
    assert result.status == "unverified" and result.attempts == 1 and len(deps.calls) == 1


@pytest.mark.parametrize("question", ["", "   \n"])
async def test_blank_question_is_rejected_before_any_work(
    question: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    deps = Deps(HITS, [GOOD])
    with pytest.raises(ValueError, match="empty"):
        await run(deps, monkeypatch, question=question)
    assert deps.embedded == [] and deps.calls == []


async def test_provider_errors_propagate(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(LLMRateLimitError):
        await run(Deps(HITS, [LLMRateLimitError("slow")]), monkeypatch)

    deps = Deps(HITS, [GOOD])

    def failing_embed(text: str) -> list[float]:
        raise EmbeddingConnectionError("offline")

    monkeypatch.setattr(rag, "search", deps.search)
    with pytest.raises(EmbeddingConnectionError):
        await answer_question(
            None,  # type: ignore[arg-type]
            "q?",
            embed_query=failing_embed,
            complete=deps.complete,
            settings=SETTINGS,
        )
    assert deps.calls == []


async def test_blocking_llm_runs_off_the_event_loop_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    deps = Deps(HITS, [GOOD])
    await run(deps, monkeypatch)
    assert deps.complete_thread is not None and deps.complete_thread != threading.get_ident()


# --- end to end on real Postgres (search, ordering and filters are the real ones) -------------


def text_chunks(texts: list[str]) -> list[TextChunk]:
    return [TextChunk(i, t, 0, len(t)) for i, t in enumerate(texts)]


def cited_ids(prompt: str) -> list[int]:
    return [int(m) for m in re.findall(r'<chunk id="(\d+)">', prompt)]


@pytest.mark.integration
async def test_end_to_end_with_real_search(session: AsyncSession) -> None:
    doc = await add_document(
        session,
        "geo",
        text_chunks(["Berlin is the capital of Germany.", "Paris is the capital of France."]),
        [basis(0), basis(1)],
    )
    paris = doc.chunks[1]

    def complete(prompt: str, system: str) -> Answer:
        assert cited_ids(prompt)[0] == paris.id  # best match first, with its real database id
        return ans(True, (paris.id, "Paris is the capital of France."), text="Paris.")

    result = await answer_question(
        session,
        "Capital of France?",
        embed_query=lambda _q: basis(1),
        complete=complete,
        settings=SETTINGS,
    )
    assert result.status == "answered"
    assert [h.chunk.id for h in result.hits][0] == paris.id
    assert result.hits[0].score == pytest.approx(1.0)


@pytest.mark.integration
async def test_end_to_end_document_filter_limits_what_the_model_sees(
    session: AsyncSession,
) -> None:
    a = await add_document(
        session, "A", text_chunks(["alpha one", "alpha two"]), [basis(0), basis(1)]
    )
    b = await add_document(session, "B", text_chunks(["beta one"]), [basis(0)])
    seen: list[list[int]] = []

    def complete(prompt: str, system: str) -> Answer:
        seen.append(cited_ids(prompt))
        return ans(False, text="not there")

    await answer_question(
        session,
        "q?",
        document_id=b.id,
        embed_query=lambda _q: basis(0),
        complete=complete,
        settings=SETTINGS,
    )
    assert seen == [[b.chunks[0].id]]
    await answer_question(
        session, "q?", embed_query=lambda _q: basis(0), complete=complete, settings=SETTINGS
    )
    assert set(seen[1]) == {c.id for c in a.chunks} | {b.chunks[0].id}
