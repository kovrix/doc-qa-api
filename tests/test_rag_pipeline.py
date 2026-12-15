"""The whole RAG pipeline on real Postgres (real search, real ordering, real ids).

Only the two network dependencies are fakes: the query embedder and the LLM. The same scenarios
run without a database in test_rag.py, where `search` itself is replaced.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.chunking import Chunk as TextChunk
from doc_qa_api.config import Settings
from doc_qa_api.embeddings import (
    EmbeddingAuthError,
    EmbeddingConnectionError,
    EmbeddingError,
    EmbeddingRateLimitError,
    EmbeddingRequestError,
)
from doc_qa_api.llm import (
    LLMAPIError,
    LLMAuthError,
    LLMError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMTruncatedError,
)
from doc_qa_api.models import Chunk
from doc_qa_api.rag import SYSTEM_PROMPT, RagResult, answer_question
from doc_qa_api.repository import add_document
from doc_qa_api.schemas import Answer, Citation
from tests.conftest import basis

pytestmark = pytest.mark.integration

SETTINGS = Settings(rag_top_k=3)
PARIS = "Paris is the capital of France."
BERLIN = "Berlin is the capital of Germany."
SEINE = "The Seine flows through Paris."
ABOUT_PARIS, ABOUT_BERLIN, ABOUT_SEINE = basis(0), basis(1), basis(2)


# --- fakes -------------------------------------------------------------------------------------


class FakeEmbedder:
    def __init__(self, vector: list[float] | None = None, error: Exception | None = None) -> None:
        self.vector, self.error = vector, error
        self.questions: list[str] = []

    def __call__(self, question: str) -> list[float]:
        self.questions.append(question)
        if self.error:
            raise self.error
        assert self.vector is not None
        return self.vector


Reply = Answer | Exception | Callable[[str], Answer]


class FakeLLM:
    """Plays back scripted replies; a callable reply is given the prompt it is answering."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.systems: list[str] = []

    def __call__(self, prompt: str, system: str) -> Answer:
        self.prompts.append(prompt)
        self.systems.append(system)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply(prompt) if callable(reply) else reply


def cite(chunk_id: int, quote: str, *, text_: str = "an answer") -> Answer:
    return Answer(answer=text_, found=True, citations=[Citation(chunk_id=chunk_id, quote=quote)])


NOT_THERE = Answer(answer="The documents do not contain this.", citations=[], found=False)


# --- corpus ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Corpus:
    paris: int
    berlin: int
    seine: int
    document_id: int


async def chunk_count(session: AsyncSession) -> int:
    return (await session.scalar(select(func.count()).select_from(Chunk))) or 0


@pytest.fixture
async def corpus(session: AsyncSession) -> Corpus:
    """Three chunks with orthogonal vectors, on an otherwise empty database.

    Existing rows are deleted inside the test transaction (rolled back afterwards), so data kept
    in the dev database by earlier experiments cannot leak into the results.
    """
    await session.execute(text("delete from documents"))
    # These tests check the pipeline, not approximate search. A document-filtered query may be
    # planned as an HNSW scan, which on a handful of tied (orthogonal) vectors sometimes returns
    # fewer rows than match; force the exact plan (seq scan + sort) so the results are stable.
    await session.execute(text("set local enable_indexscan = off"))
    doc = await add_document(
        session,
        "geo",
        [TextChunk(i, t, 0, len(t)) for i, t in enumerate([PARIS, BERLIN, SEINE])],
        [ABOUT_PARIS, ABOUT_BERLIN, ABOUT_SEINE],
    )
    paris, berlin, seine = (c.id for c in doc.chunks)
    return Corpus(paris, berlin, seine, doc.id)


async def ask(
    session: AsyncSession,
    embedder: FakeEmbedder,
    llm: FakeLLM,
    question: str = "What is the capital of France?",
    **kwargs: object,
) -> RagResult:
    return await answer_question(
        session,
        question,
        embed_query=embedder,
        complete=llm,
        settings=SETTINGS,
        **kwargs,  # type: ignore[arg-type]
    )


# --- 1. success --------------------------------------------------------------------------------


async def test_success_returns_a_verified_answer_with_the_best_chunk_first(
    session: AsyncSession, corpus: Corpus
) -> None:
    embedder = FakeEmbedder(ABOUT_PARIS)
    llm = FakeLLM(cite(corpus.paris, PARIS, text_="Paris."))

    result = await ask(session, embedder, llm)

    assert result.status == "answered"
    assert result.answer.answer == "Paris."
    assert [c.chunk_id for c in result.answer.citations] == [corpus.paris]
    assert result.attempts == 1 and result.problems == [] and result.rejected is None
    assert result.hits[0].chunk.id == corpus.paris
    assert result.hits[0].score == pytest.approx(1.0)
    assert embedder.questions == ["What is the capital of France?"]  # embedded once, as asked
    assert len(llm.prompts) == 1 and llm.systems == [SYSTEM_PROMPT]
    prompt = llm.prompts[0]
    assert prompt.index(f'id="{corpus.paris}"') < prompt.index(f'id="{corpus.berlin}"')
    assert "Question: What is the capital of France?" in prompt


async def test_success_respects_k(session: AsyncSession, corpus: Corpus) -> None:
    llm = FakeLLM(cite(corpus.paris, PARIS))

    result = await ask(session, FakeEmbedder(ABOUT_PARIS), llm, k=1)

    assert [h.chunk.id for h in result.hits] == [corpus.paris]
    assert llm.prompts[0].count("<chunk id=") == 1  # the model saw exactly one chunk


async def test_success_respects_the_document_filter(session: AsyncSession, corpus: Corpus) -> None:
    other = await add_document(
        session, "other", [TextChunk(0, "Madrid is in Spain.", 0, 19)], [basis(5)]
    )
    llm = FakeLLM(cite(corpus.paris, PARIS), cite(corpus.paris, PARIS))

    anywhere = await ask(session, FakeEmbedder(basis(5)), llm)
    assert anywhere.hits[0].chunk.id == other.chunks[0].id  # closest overall is the other doc

    filtered = await ask(session, FakeEmbedder(basis(5)), llm, document_id=corpus.document_id)
    assert {h.chunk.document_id for h in filtered.hits} == {corpus.document_id}
    assert "Madrid" not in llm.prompts[1]  # the other document never reached the prompt


# --- 2. no answer in the documents -------------------------------------------------------------


async def test_no_answer_is_reported_as_not_found_with_the_chunks_that_were_shown(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeLLM(NOT_THERE)

    result = await ask(session, FakeEmbedder(ABOUT_SEINE), llm, "Who painted the Mona Lisa?")

    assert result.status == "not_found"
    assert result.answer.found is False and result.answer.citations == []
    assert result.answer.answer == "The documents do not contain this."
    assert result.attempts == 1 and result.rejected is None
    assert len(result.hits) == 3  # the model did see chunks; it just found no answer in them


# --- 3. answer rejected by citation verification -----------------------------------------------


async def test_fabricated_quote_twice_gives_unverified_and_no_answer_text(
    session: AsyncSession, corpus: Corpus
) -> None:
    fabricated = cite(corpus.paris, "Paris is the capital of Spain.", text_="Spain.")
    llm = FakeLLM(fabricated, fabricated)

    result = await ask(session, FakeEmbedder(ABOUT_PARIS), llm)

    assert result.status == "unverified"
    assert result.answer == Answer(answer="", citations=[], found=False)  # nothing to show
    assert result.rejected == fabricated  # kept for logs only
    assert result.attempts == 2 and len(llm.prompts) == 2
    assert f"is not in chunk {corpus.paris}" in result.problems[0]
    assert "rejected by an automatic check" in llm.prompts[1]  # the retry names the problem
    assert "rejected by an automatic check" not in llm.prompts[0]


async def test_a_corrected_second_attempt_is_accepted(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeLLM(cite(corpus.paris, "made up quote"), cite(corpus.paris, PARIS, text_="Paris."))

    result = await ask(session, FakeEmbedder(ABOUT_PARIS), llm)

    assert result.status == "answered" and result.attempts == 2
    assert result.answer.answer == "Paris." and result.problems == []


async def test_citing_a_real_chunk_that_was_not_in_the_prompt_is_rejected(
    session: AsyncSession, corpus: Corpus
) -> None:
    """The id exists in the database and the quote is genuine, but with k=1 the model was only
    shown the Paris chunk, so citing Berlin cannot count as grounded in what it saw."""
    sneaky = cite(corpus.berlin, BERLIN, text_="Germany.")
    llm = FakeLLM(sneaky, sneaky)

    result = await ask(session, FakeEmbedder(ABOUT_PARIS), llm, k=1)

    assert result.status == "unverified"
    assert result.problems == [f"cites chunk {corpus.berlin}, which was not provided"]
    assert [h.chunk.id for h in result.hits] == [corpus.paris]


async def test_inconsistent_found_flag_is_rejected(session: AsyncSession, corpus: Corpus) -> None:
    claims_found_without_proof = Answer(answer="Paris.", citations=[], found=True)
    llm = FakeLLM(claims_found_without_proof, claims_found_without_proof)

    result = await ask(session, FakeEmbedder(ABOUT_PARIS), llm)

    assert result.status == "unverified"
    assert "no citations" in result.problems[0]


# --- 4. embedding failure ----------------------------------------------------------------------

EMBEDDING_ERRORS: list[EmbeddingError] = [
    EmbeddingAuthError("bad key"),
    EmbeddingRateLimitError("slow down"),
    EmbeddingRequestError("too long"),
    EmbeddingConnectionError("offline"),
]


@pytest.mark.parametrize("error", EMBEDDING_ERRORS, ids=lambda e: type(e).__name__)
async def test_embedding_failure_propagates_and_the_llm_is_never_called(
    error: EmbeddingError, session: AsyncSession, corpus: Corpus
) -> None:
    embedder, llm = FakeEmbedder(error=error), FakeLLM()
    before = await chunk_count(session)

    with pytest.raises(type(error)):
        await ask(session, embedder, llm)

    assert len(embedder.questions) == 1  # no hidden retry loop of our own
    assert llm.prompts == []
    assert await chunk_count(session) == before  # answering never writes


# --- 5. LLM failure ----------------------------------------------------------------------------

LLM_ERRORS: list[LLMError] = [
    LLMAuthError("no credentials"),
    LLMRateLimitError("slow down"),
    LLMAPIError("server error", 503),
    LLMRefusalError("declined", "cyber"),
    LLMTruncatedError("cut off"),
]


@pytest.mark.parametrize("error", LLM_ERRORS, ids=lambda e: type(e).__name__)
async def test_llm_failure_propagates_without_retrying(
    error: LLMError, session: AsyncSession, corpus: Corpus
) -> None:
    embedder, llm = FakeEmbedder(ABOUT_PARIS), FakeLLM(error, cite(corpus.paris, PARIS))
    before = await chunk_count(session)

    with pytest.raises(type(error)):
        await ask(session, embedder, llm)

    assert len(embedder.questions) == 1
    assert len(llm.prompts) == 1  # a provider error is not a verification failure: no retry
    assert await chunk_count(session) == before


async def test_llm_failure_on_the_retry_still_propagates(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeLLM(cite(corpus.paris, "made up quote"), LLMRateLimitError("slow down"))

    with pytest.raises(LLMRateLimitError):
        await ask(session, FakeEmbedder(ABOUT_PARIS), llm)

    assert len(llm.prompts) == 2


# --- 6. empty database -------------------------------------------------------------------------


async def test_empty_database_is_not_found_and_the_llm_is_never_called(
    session: AsyncSession,
) -> None:
    await session.execute(text("delete from documents"))
    assert await chunk_count(session) == 0
    embedder, llm = FakeEmbedder(ABOUT_PARIS), FakeLLM()

    result = await ask(session, embedder, llm)

    assert result.status == "not_found"
    assert result.answer == Answer(answer="", citations=[], found=False)
    assert result.hits == [] and result.attempts == 0 and result.problems == []
    assert embedder.questions == ["What is the capital of France?"]  # still embedded to search
    assert llm.prompts == []  # nothing to ground an answer in, so no paid call


async def test_unknown_document_filter_is_not_found_without_calling_the_llm(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeLLM()
    result = await ask(session, FakeEmbedder(ABOUT_PARIS), llm, document_id=-1)
    assert result.status == "not_found" and result.hits == [] and llm.prompts == []


async def test_document_without_chunks_is_not_found(session: AsyncSession, corpus: Corpus) -> None:
    empty = await add_document(session, "empty", [], [])
    llm = FakeLLM()
    result = await ask(session, FakeEmbedder(ABOUT_PARIS), llm, document_id=empty.id)
    assert result.status == "not_found" and result.attempts == 0 and llm.prompts == []
