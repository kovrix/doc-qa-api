"""HTTP API tests.

Real Postgres (the rolled-back `session` fixture, so those tests skip without the database), a
fake Anthropic client that plays the model, and fake embedders: no network. Requests go through
httpx's ASGI transport in the test's own event loop, so the app shares the test's session.
"""

import asyncio
import json
import unicodedata
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx
import httpx2
import pytest
from fastapi.sse import ServerSentEvent
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api import api
from doc_qa_api.agent import AgentResult, EventHandler, StepStarted
from doc_qa_api.api import (
    create_app,
    get_anthropic,
    get_document_embedder,
    get_query_embedder,
    get_session,
    stream_answer,
)
from doc_qa_api.chunking import Chunk as TextChunk
from doc_qa_api.config import Settings
from doc_qa_api.embeddings import (
    EmbeddingConnectionError,
    EmbeddingError,
    EmbeddingRateLimitError,
    EmbeddingResult,
)
from doc_qa_api.repository import add_document
from tests.conftest import basis
from tests.test_agent import FakeClient, answer, reply, search_call, submit_call


def make_settings(**overrides: Any) -> Settings:
    """Settings with access control pinned off, so a developer's .env cannot change these tests."""
    base: dict[str, Any] = {
        "rag_top_k": 3,
        "agent_max_steps": 3,
        "environment": "development",
        "access_code": None,
        "client_ip_header": None,
    }
    return Settings(**{**base, **overrides})


SETTINGS = make_settings()

# The "uploaded" text and the one chunk of it that gets cited (chunk offsets are positions in it).
PREFIX = "Geography notes. " * 6
CHUNK_TEXT = "Intro line. Paris is the capital of France.\nIt lies on the Seine."
UPLOADED_TEXT = PREFIX + CHUNK_TEXT
CHUNK_START = len(PREFIX)
QUOTE = "Paris is the capital of France."


# --- helpers -----------------------------------------------------------------------------------


def parse_sse(body: str) -> list[tuple[str, Any]]:
    """The (event name, decoded JSON data) pairs of a text/event-stream body; comments skipped."""
    events: list[tuple[str, Any]] = []
    for block in body.split("\n\n"):
        name = "message"
        data: list[str] = []
        for line in block.splitlines():
            field, _, value = line.partition(":")
            if not field:  # a ": ping" comment
                continue
            value = value.removeprefix(" ")
            if field == "event":
                name = value
            elif field == "data":
                data.append(value)
        if data:
            events.append((name, json.loads("\n".join(data))))
    return events


def names(events: list[tuple[str, Any]]) -> list[str]:
    return [name for name, _ in events]


def fake_query_embedder(_query: str) -> list[float]:
    return basis(0)


async def no_session() -> AsyncIterator[AsyncSession]:
    """For tests that never reach the database (validation fails first)."""
    yield None  # type: ignore[misc]


@asynccontextmanager
async def api_client(
    session: AsyncSession | None = None,
    *,
    llm: FakeClient | None = None,
    settings: Settings = SETTINGS,
    embed_documents: Any = None,
    clock: Callable[[], float] | None = None,
    headers: httpx.Headers | Mapping[str, str] | None = None,
) -> AsyncGenerator[httpx.AsyncClient]:
    app = create_app(settings, clock=clock) if clock is not None else create_app(settings)

    async def use_session() -> AsyncIterator[AsyncSession]:
        yield session  # type: ignore[misc]

    fake_llm = llm or FakeClient()  # no replies: any model call would raise
    app.dependency_overrides[get_session] = use_session if session is not None else no_session
    app.dependency_overrides[get_anthropic] = lambda: fake_llm.as_client()
    app.dependency_overrides[get_query_embedder] = lambda: fake_query_embedder
    if embed_documents is not None:
        app.dependency_overrides[get_document_embedder] = lambda: embed_documents
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as http:
        yield http


@dataclass
class Corpus:
    geography_id: int
    paris_chunk_id: int
    berlin_chunk_id: int
    notes_id: int
    cats_chunk_id: int


@pytest.fixture
async def corpus(session: AsyncSession) -> Corpus:
    """Two documents. Rows left in the dev database are deleted (the test rolls back)."""
    await session.execute(text("delete from documents"))
    paris = TextChunk(0, CHUNK_TEXT, CHUNK_START, CHUNK_START + len(CHUNK_TEXT))
    berlin = TextChunk(1, "Berlin is the capital of Germany.", 500, 533)
    geography = await add_document(session, "Geography", [paris, berlin], [basis(0), basis(1)])
    cats = TextChunk(0, "Cats sleep a lot.", 0, 17)
    notes = await add_document(session, "Notes", [cats], [basis(2)])
    return Corpus(
        geography_id=geography.id,
        paris_chunk_id=geography.chunks[0].id,
        berlin_chunk_id=geography.chunks[1].id,
        notes_id=notes.id,
        cats_chunk_id=notes.chunks[0].id,
    )


# --- POST /ask: the event stream ---------------------------------------------------------------


async def test_ask_streams_progress_then_a_verified_answer(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeClient(
        reply(search_call("c1", "capital of France")),
        reply(
            submit_call("s1", answer(True, (corpus.paris_chunk_id, QUOTE), text="It is Paris.")),
        ),
    )
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "What is the capital of France?"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    assert names(events) == ["step", "search", "step", "answer", "done"]
    step1, search, step2, final, done = (data for _, data in events)
    assert step1 == {"step": 1, "max_steps": 3}
    assert step2 == {"step": 2, "max_steps": 3}
    assert search["query"] == "capital of France" and search["document_id"] is None
    # Only the best hit has a defined place: the other two chunks tie at a score of 0.
    assert search["hits"][0]["chunk_id"] == corpus.paris_chunk_id
    assert search["hits"][0]["score"] == pytest.approx(1.0)
    assert {h["chunk_id"] for h in search["hits"]} == {
        corpus.paris_chunk_id,
        corpus.berlin_chunk_id,
        corpus.cats_chunk_id,
    }
    assert done == {}

    (citation,) = final["citations"]
    assert citation == {
        "document_id": corpus.geography_id,
        "document_title": "Geography",
        "chunk_id": corpus.paris_chunk_id,
        "quote": QUOTE,
        "start": CHUNK_START + CHUNK_TEXT.index(QUOTE),
        "end": CHUNK_START + CHUNK_TEXT.index(QUOTE) + len(QUOTE),
    }
    # The point of start/end: they index the text as it was uploaded, so a UI can highlight it.
    assert UPLOADED_TEXT[citation["start"] : citation["end"]] == QUOTE
    assert {k: v for k, v in final.items() if k != "citations"} == {
        "status": "answered",
        "found": True,
        "answer": "It is Paris.",
        "steps": 2,
        "searches": 1,
    }
    assert len(llm.requests) == 2  # the model, not the endpoint, decided to search


async def test_ask_reports_not_found_with_no_citations(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeClient(
        reply(search_call("c1", "population of Mars")),
        reply(submit_call("s1", answer(False, text="The documents do not say."))),
    )
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "How many people live on Mars?"})

    events = parse_sse(response.text)
    assert names(events) == ["step", "search", "step", "answer", "done"]
    assert events[3][1] == {
        "status": "not_found",
        "found": False,
        "answer": "The documents do not say.",
        "citations": [],
        "steps": 2,
        "searches": 1,
    }


async def test_ask_small_talk_streams_no_search_event(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeClient(reply(submit_call("s1", answer(False, text="Hello! Ask me anything."))))
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "Привіт!"})

    events = parse_sse(response.text)
    assert names(events) == ["step", "answer", "done"]
    assert events[1][1]["searches"] == 0 and events[1][1]["status"] == "not_found"


async def test_ask_scopes_the_search_to_the_requested_document(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeClient(
        reply(search_call("c1", "anything")),
        reply(submit_call("s1", answer(False, text="Nothing relevant."))),
    )
    async with api_client(session, llm=llm) as http:
        response = await http.post(
            "/ask", json={"question": "What about cats?", "document_id": corpus.notes_id}
        )

    search = parse_sse(response.text)[1][1]
    assert search["document_id"] == corpus.notes_id
    assert {h["document_id"] for h in search["hits"]} == {corpus.notes_id}
    assert [h["chunk_id"] for h in search["hits"]] == [corpus.cats_chunk_id]


async def test_ask_an_llm_failure_midstream_becomes_an_error_event(
    session: AsyncSession, corpus: Corpus
) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    overloaded = anthropic.RateLimitError(
        "secret provider detail: org-1234 over quota",
        response=httpx2.Response(429, request=request),
        body=None,
    )
    llm = FakeClient(reply(search_call("c1", "capital of France")), overloaded)
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "What is the capital of France?"})

    # The status line went out with the first event, so the failure travels inside the stream.
    assert response.status_code == 200
    events = parse_sse(response.text)
    assert names(events) == ["step", "search", "step", "error", "done"]
    error = events[3][1]
    assert error["code"] == "llm_rate_limited"
    assert "org-1234" not in response.text and "secret" not in response.text  # nothing leaks


async def test_ask_streams_an_unverified_status_when_citations_never_check_out(
    session: AsyncSession, corpus: Corpus
) -> None:
    invented = answer(True, (999_999, "Never said"), text="Made up.")
    llm = FakeClient(*(reply(submit_call(f"s{i}", invented)) for i in range(3)))
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "Tell me something"})

    events = parse_sse(response.text)
    assert names(events) == [
        *("step", "rejected") * 3,  # three steps, each draft rejected
        "answer",
        "done",
    ]
    assert events[1][1]["problems"] == ["cites chunk 999999, which was not provided"]
    assert events[-2][1] == {
        "status": "unverified",
        "found": False,
        "answer": "",  # the rejected draft is never shown
        "citations": [],
        "steps": 3,
        "searches": 0,
    }


async def test_ask_falls_back_to_the_chunk_span_when_the_quote_cannot_be_located(
    session: AsyncSession,
) -> None:
    # The chunk holds decomposed Unicode, the model quotes the composed form: verification
    # accepts that, but the quote has no exact offset in the raw text.
    await session.execute(text("delete from documents"))
    chunk_text = unicodedata.normalize("NFD", "Найбільша ріка України — Дніпро.")
    chunk = TextChunk(0, chunk_text, 40, 40 + len(chunk_text))
    doc = await add_document(session, "Ріки", [chunk], [basis(0)])
    quote = unicodedata.normalize("NFC", "ріка України")
    llm = FakeClient(
        reply(search_call("c1", "найбільша ріка")),
        reply(submit_call("s1", answer(True, (doc.chunks[0].id, quote), text="Дніпро."))),
    )
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "Яка найбільша ріка?"})

    (citation,) = parse_sse(response.text)[-2][1]["citations"]
    assert citation["quote"] == quote  # the model's wording: it is not in the raw text
    assert (citation["start"], citation["end"]) == (40, 40 + len(chunk_text))  # the whole chunk
    assert citation["document_title"] == "Ріки"


class SessionProbe(FakeClient):
    """Records whether the session still holds a transaction whenever the model is called."""

    def __init__(self, session: AsyncSession, *replies: Any) -> None:
        super().__init__(*replies)
        self.session = session
        self.in_transaction: list[bool] = []

    def create(self, **kwargs: Any) -> Any:
        self.in_transaction.append(self.session.in_transaction())
        return super().create(**kwargs)


async def test_ask_holds_no_database_transaction_while_the_model_thinks(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = SessionProbe(
        session,
        reply(search_call("c1", "capital of France")),
        reply(search_call("c2", "capital of Germany")),
        reply(submit_call("s1", answer(False, text="Not sure."))),
    )
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "Which capitals do you know?"})

    assert names(parse_sse(response.text)).count("search") == 2
    # A connection checked out for the whole stream would let a few /ask calls exhaust the pool.
    assert llm.in_transaction == [False, False, False]


async def test_ask_with_nothing_uploaded_answers_without_calling_the_model(
    session: AsyncSession,
) -> None:
    await session.execute(text("delete from documents"))
    llm = FakeClient()  # any model call would raise
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "How long is the Dnieper?"})

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert names(events) == ["answer", "done"]
    assert events[0][1] == {
        "status": "not_found",
        "found": False,
        "answer": "There is nothing to search yet: no document text has been uploaded.",
        "citations": [],
        "steps": 0,
        "searches": 0,
    }
    assert llm.requests == []


async def test_ask_about_a_document_without_chunks_also_skips_the_model(
    session: AsyncSession, corpus: Corpus
) -> None:
    empty = await add_document(session, "Empty", [], [])
    llm = FakeClient()
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "Anything?", "document_id": empty.id})

    assert names(parse_sse(response.text)) == ["answer", "done"]  # others have chunks, this not
    assert llm.requests == []


# --- POST /ask: rejected before the stream starts ----------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"question": ""},
        {"question": "   \n\t "},
        {},
        {"question": "x" * 2001},
        {"question": "ok", "document_id": 0},
        {"question": "ok", "document_id": 2**40},
        {"question": "ok", "document_id": "abc"},
    ],
)
async def test_ask_invalid_input_is_422_and_never_reaches_the_model(body: dict[str, Any]) -> None:
    llm = FakeClient()
    async with api_client(llm=llm) as http:
        response = await http.post("/ask", json=body)

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")
    assert llm.requests == []


async def test_ask_unknown_document_is_404_and_never_reaches_the_model(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeClient()
    async with api_client(session, llm=llm) as http:
        response = await http.post("/ask", json={"question": "Hi?", "document_id": 424_242})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")  # not an event stream
    assert "424242" in response.json()["detail"]
    assert llm.requests == []


# --- stream_answer: relaying, failure and disconnect -------------------------------------------


async def test_stream_answer_cancels_the_agent_when_the_consumer_goes_away() -> None:
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def run(on_event: EventHandler) -> AgentResult:
        on_event(StepStarted(1, 3))
        started.set()
        try:
            await asyncio.Event().wait()  # a model call that never returns
        except asyncio.CancelledError:
            cancelled.set()
            raise
        raise AssertionError("unreachable")

    stream = stream_answer(run, None)  # type: ignore[arg-type]  # the session is not used here
    first = await anext(stream)
    assert first.event == "step" and started.is_set()

    async with asyncio.timeout(5):  # a generator that waits for the agent would hang here
        await stream.aclose()  # what happens when the client disconnects

    assert cancelled.is_set()


async def test_stream_answer_turns_an_unexpected_failure_into_a_generic_error_event() -> None:
    async def run(on_event: EventHandler) -> AgentResult:
        on_event(StepStarted(1, 3))
        raise RuntimeError("secret internals: db password=hunter2")

    events = [e async for e in stream_answer(run, None)]  # type: ignore[arg-type]

    assert [e.event for e in events] == ["step", "error", "done"]
    assert events[1].data.code == "internal_error"
    assert "hunter2" not in events[1].data.message


async def test_stream_answer_delivers_events_in_the_order_they_were_emitted() -> None:
    async def run(on_event: EventHandler) -> AgentResult:
        for step in (1, 2, 3):
            on_event(StepStarted(step, 3))
            await asyncio.sleep(0)
        return AgentResult(answer(False), "not_found", 3, [], [], [], [], None)

    events: list[ServerSentEvent] = [e async for e in stream_answer(run, None)]  # type: ignore[arg-type]

    assert [e.event for e in events] == ["step", "step", "step", "answer", "done"]
    assert [e.data.step for e in events[:3]] == [1, 2, 3]


# --- documents ---------------------------------------------------------------------------------


class RecordingEmbedder:
    """Fake document embedder: one distinct basis vector per text, remembers what it got."""

    def __init__(self, error: EmbeddingError | None = None) -> None:
        self.error = error
        self.calls: list[list[str]] = []

    def __call__(self, texts: list[str]) -> EmbeddingResult:
        self.calls.append(texts)
        if self.error:
            raise self.error
        return EmbeddingResult(vectors=[basis(i) for i in range(len(texts))], total_tokens=1)


SMALL_CHUNKS = make_settings(chunk_max_chars=60, chunk_overlap=0)


async def test_document_lifecycle(session: AsyncSession) -> None:
    await session.execute(text("delete from documents"))
    embedder = RecordingEmbedder()
    body = "word " * 60  # 300 characters: several chunks of at most 60

    async with api_client(session, settings=SMALL_CHUNKS, embed_documents=embedder) as http:
        first = await http.post("/documents", json={"title": "  Notes  ", "text": body})
        second = await http.post("/documents", json={"title": "Second", "text": "Short note."})
        listing = await http.get("/documents")
        gone = await http.delete(f"/documents/{first.json()['id']}")
        after = await http.get("/documents")
        again = await http.delete(f"/documents/{first.json()['id']}")

    assert first.status_code == 201
    created = first.json()
    assert created["title"] == "Notes"  # trimmed
    assert created["chunks"] == len(embedder.calls[0]) > 1
    assert created["created_at"]
    assert "".join(embedder.calls[0]) == body  # no overlap here: the chunks tile the text
    assert [(d["id"], d["title"], d["chunks"]) for d in listing.json()] == [
        (second.json()["id"], "Second", 1),
        (created["id"], "Notes", created["chunks"]),
    ]  # newest first
    assert gone.status_code == 204 and gone.content == b""
    assert [d["title"] for d in after.json()] == ["Second"]
    assert again.status_code == 404
    left = await session.scalar(text("select count(*) from chunks"))
    assert left == 1  # the deleted document's chunks went with it


async def test_read_document_returns_the_text_it_was_uploaded_with(
    session: AsyncSession,
) -> None:
    await session.execute(text("delete from documents"))
    body = "Перший абзац про річку.\n\nDruhyi abzats. Third one, a bit longer than the rest.\n"
    async with api_client(
        session, settings=SMALL_CHUNKS, embed_documents=RecordingEmbedder()
    ) as http:
        created = (await http.post("/documents", json={"title": "Notes", "text": body})).json()
        response = await http.get(f"/documents/{created['id']}")

    assert response.status_code == 200
    assert response.json() == {
        "id": created["id"],
        "title": "Notes",
        "created_at": created["created_at"],
        "chunks": created["chunks"],
        "text": body,
    }
    assert created["chunks"] > 1  # it really was rebuilt from several overlapping-free chunks


async def test_citation_offsets_from_ask_index_the_text_of_read_document(
    session: AsyncSession, corpus: Corpus
) -> None:
    llm = FakeClient(
        reply(search_call("c1", "capital of France")),
        reply(submit_call("s1", answer(True, (corpus.paris_chunk_id, QUOTE), text="Paris."))),
    )
    async with api_client(session, llm=llm) as http:
        stream = await http.post("/ask", json={"question": "Capital of France?"})
        (citation,) = parse_sse(stream.text)[-2][1]["citations"]
        document = (await http.get(f"/documents/{citation['document_id']}")).json()

    # The whole point of the two endpoints together: a UI can highlight text[start:end].
    assert document["text"][citation["start"] : citation["end"]] == citation["quote"] == QUOTE


async def test_read_document_unknown_id_is_404(session: AsyncSession, corpus: Corpus) -> None:
    async with api_client(session) as http:
        response = await http.get("/documents/424242")
    assert response.status_code == 404
    assert "424242" in response.json()["detail"]


@pytest.mark.parametrize("document_id", ["0", "abc", str(2**40)])
async def test_read_document_with_an_invalid_id_is_422(document_id: str) -> None:
    async with api_client() as http:
        response = await http.get(f"/documents/{document_id}")
    assert response.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"title": "No text"},
        {"text": "No title"},
        {"title": "", "text": "x"},
        {"title": "   ", "text": "x"},
        {"title": "t" * 201, "text": "x"},
        {"title": "Blank", "text": ""},
        {"title": "Blank", "text": " \n\t  "},
    ],
)
async def test_upload_with_invalid_input_is_422_and_embeds_nothing(body: dict[str, Any]) -> None:
    embedder = RecordingEmbedder()
    async with api_client(embed_documents=embedder) as http:
        response = await http.post("/documents", json=body)

    assert response.status_code == 422
    assert embedder.calls == []


async def test_upload_over_the_size_limit_is_413_and_embeds_nothing() -> None:
    embedder = RecordingEmbedder()
    small = make_settings(max_request_bytes=1000)
    async with api_client(settings=small, embed_documents=embedder) as http:
        response = await http.post("/documents", json={"title": "Big", "text": "a" * 5000})

    assert response.status_code == 413
    assert embedder.calls == []


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (EmbeddingConnectionError("host secret-host.internal unreachable"), 502),
        (EmbeddingRateLimitError("quota of org-77 exceeded"), 503),
    ],
)
async def test_upload_embedding_failure_stores_nothing_and_leaks_nothing(
    session: AsyncSession, error: EmbeddingError, status: int
) -> None:
    await session.execute(text("delete from documents"))
    async with api_client(session, embed_documents=RecordingEmbedder(error)) as http:
        response = await http.post("/documents", json={"title": "T", "text": "Some text."})
        listing = await http.get("/documents")

    assert response.status_code == status
    assert "secret-host" not in response.text and "org-77" not in response.text
    assert listing.json() == []


@pytest.mark.parametrize("document_id", ["0", "abc", str(2**40)])
async def test_delete_with_an_invalid_id_is_422(document_id: str) -> None:
    async with api_client() as http:
        response = await http.delete(f"/documents/{document_id}")
    assert response.status_code == 422


# --- lifespan ----------------------------------------------------------------------------------


class FakeEngine:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def dispose(self) -> None:
        self.log.append("engine disposed")


class FakeAnthropic:
    log: list[str]

    def close(self) -> None:
        self.log.append("anthropic closed")


async def test_lifespan_opens_one_engine_and_one_client_and_closes_both(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log: list[str] = []
    FakeAnthropic.log = log

    def fake_engine(_settings: Settings) -> FakeEngine:
        return FakeEngine(log)

    monkeypatch.setattr(api, "make_engine", fake_engine)
    monkeypatch.setattr(api.anthropic, "Anthropic", FakeAnthropic)
    app = create_app(SETTINGS)

    async with app.router.lifespan_context(app):
        assert isinstance(app.state.anthropic, FakeAnthropic)
        assert app.state.settings is SETTINGS
        assert log == []  # nothing is closed while the app serves

    assert log == ["anthropic closed", "engine disposed"]  # the client first, then the engine


async def test_lifespan_disposes_the_engine_when_startup_fails_halfway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log: list[str] = []

    def broken_client() -> None:
        raise RuntimeError("no credentials profile")

    def fake_engine(_settings: Settings) -> FakeEngine:
        return FakeEngine(log)

    monkeypatch.setattr(api, "make_engine", fake_engine)
    monkeypatch.setattr(api.anthropic, "Anthropic", broken_client)
    app = create_app(SETTINGS)

    with pytest.raises(RuntimeError, match="no credentials profile"):
        async with app.router.lifespan_context(app):
            pytest.fail("the app must not start")

    assert log == ["engine disposed"]


def test_agent_events_are_plain_dataclasses_with_no_http_in_them() -> None:
    # The agent must not depend on the web layer: importing it must not pull FastAPI in.
    import subprocess
    import sys

    code = "import sys, doc_qa_api.agent; sys.exit('fastapi' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
