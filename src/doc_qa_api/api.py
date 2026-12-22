"""HTTP layer: documents CRUD and POST /ask, which streams the agent's progress as SSE.

Run it with `uv run fastapi dev src/doc_qa_api/api.py`. The agent knows nothing about HTTP: it
reports progress through its `on_event` callback and this module turns that into events (the
protocol is described in api_schemas).

One engine and one Anthropic client live for the whole process (lifespan) and are closed on
shutdown; every request gets its own database session.
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Annotated, Any, cast

import anthropic
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Request, Response
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from doc_qa_api.agent import (
    AgentEvent,
    AgentResult,
    AnswerRejected,
    EventHandler,
    SearchFinished,
    StepStarted,
    run_agent,
)
from doc_qa_api.api_schemas import (
    MAX_ID,
    AnswerData,
    AskRequest,
    CitationData,
    DocumentCreate,
    DocumentDetail,
    DocumentOut,
    DoneData,
    ErrorData,
    HitData,
    RejectedData,
    SearchData,
    StepData,
)
from doc_qa_api.chunking import join_chunks
from doc_qa_api.config import Settings, get_settings
from doc_qa_api.db import make_engine
from doc_qa_api.embeddings import EmbeddingError, EmbeddingRateLimitError
from doc_qa_api.frontend import FrontendCacheMiddleware, public_paths, resolve_frontend_dir
from doc_qa_api.ingest import Embedder, embed_documents, ingest_document
from doc_qa_api.llm import (
    LLMError,
    LLMInvalidOutputError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMTruncatedError,
)
from doc_qa_api.rag import QueryEmbedder, default_embed_query, locate_quote
from doc_qa_api.repository import (
    delete_document,
    document_titles,
    get_document,
    get_document_chunks,
    has_chunks,
    list_documents,
)
from doc_qa_api.security import (
    DOCS_PATHS,
    HEALTH_PATH,
    AccessMiddleware,
    Clock,
    Limits,
    RateLimited,
    check_serving_config,
    client_ip,
    configured_code,
)

log = logging.getLogger(__name__)


# --- dependencies (tests override these with fakes) --------------------------------------------


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.sessionmaker)
    async with factory() as session:
        yield session


def get_anthropic(request: Request) -> anthropic.Anthropic:
    return cast(anthropic.Anthropic, request.app.state.anthropic)


def get_query_embedder() -> QueryEmbedder:
    return default_embed_query


def get_document_embedder() -> Embedder:
    return embed_documents


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
AnthropicDep = Annotated[anthropic.Anthropic, Depends(get_anthropic)]
QueryEmbedderDep = Annotated[QueryEmbedder, Depends(get_query_embedder)]
DocumentEmbedderDep = Annotated[Embedder, Depends(get_document_embedder)]


async def require_document(body: AskRequest, session: SessionDep) -> None:
    """404 before the stream starts: afterwards the status line is already sent."""
    if body.document_id is not None and await get_document(session, body.document_id) is None:
        raise HTTPException(status_code=404, detail=f"Document {body.document_id} not found")


def _limits(request: Request) -> Limits:
    return cast(Limits, request.app.state.limits)


async def limit_asks(
    request: Request, settings: SettingsDep, _document: Annotated[None, Depends(require_document)]
) -> None:
    """Per-IP limit, then the daily cap. Runs only for a well-formed request to a document that
    exists (so refused 422/404 requests cost nothing), and before the stream, so a refusal is a
    real 429. The per-IP check comes first: a client over its own limit never eats the daily cap.
    """
    limits = _limits(request)
    wait = limits.ask.hit(client_ip(request, settings.client_ip_header))
    if wait is not None:
        raise RateLimited("rate_limited", "Too many questions from your address.", wait)
    wait = limits.daily_ask.hit()
    if wait is not None:
        raise RateLimited("daily_limit", "The service's daily question limit is used up.", wait)


async def limit_uploads(request: Request, settings: SettingsDep, body: DocumentCreate) -> None:
    """Per-IP limit on uploads (each one costs embedding requests). The body parameter makes the
    check run only after the request validated, like limit_asks."""
    _ = body
    wait = _limits(request).upload.hit(client_ip(request, settings.client_ip_header))
    if wait is not None:
        raise RateLimited("rate_limited", "Too many uploads from your address.", wait)


# Access control is AccessMiddleware (create_app): it runs before routing and body parsing.
router = APIRouter()
public_router = APIRouter()


# The answer when there are no chunks to search (no document, or a document without text).
NOTHING_TO_SEARCH: dict[str, Any] = {
    "status": "not_found",
    "found": False,
    "answer": "There is nothing to search yet: no document text has been uploaded.",
    "citations": [],
    "steps": 0,
    "searches": 0,
}


@public_router.get(HEALTH_PATH)
async def health() -> dict[str, str]:
    """Liveness for the platform's health check: no code needed, no database, no cost."""
    return {"status": "ok"}


# --- documents ---------------------------------------------------------------------------------


@router.post("/documents", status_code=201, dependencies=[Depends(limit_uploads)])
async def create_document(
    body: DocumentCreate,
    session: SessionDep,
    settings: SettingsDep,
    embed: DocumentEmbedderDep,
) -> DocumentOut:
    try:
        document = await ingest_document(
            session, body.title, body.text, embed=embed, settings=settings
        )
    except EmbeddingRateLimitError as exc:
        log.warning("embedding provider rate limit during upload: %s", exc)
        raise HTTPException(503, "The embedding provider is rate limited; retry shortly.") from exc
    except EmbeddingError as exc:
        log.error("embedding failed during upload: %s", exc)
        raise HTTPException(502, "The embedding provider failed; nothing was stored.") from exc
    await session.commit()
    summary = await get_document(session, document.id)
    assert summary is not None  # just committed
    return DocumentOut.from_summary(summary)


@router.get("/documents")
async def list_all_documents(session: SessionDep) -> list[DocumentOut]:
    return [DocumentOut.from_summary(s) for s in await list_documents(session)]


@router.get("/documents/{document_id}")
async def read_document(
    document_id: Annotated[int, Path(ge=1, le=MAX_ID)], session: SessionDep
) -> DocumentDetail:
    summary = await get_document(session, document_id)
    if summary is None:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found")
    text = join_chunks(await get_document_chunks(session, document_id))
    return DocumentDetail(**DocumentOut.from_summary(summary).model_dump(), text=text)


@router.delete("/documents/{document_id}", status_code=204)
async def remove_document(
    document_id: Annotated[int, Path(ge=1, le=MAX_ID)], session: SessionDep
) -> Response:
    if not await delete_document(session, document_id):
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found")
    await session.commit()
    return Response(status_code=204)


# --- /ask: the agent's progress as server-sent events ------------------------------------------

# Runs the agent, reporting progress to the handler it is given.
AgentRunner = Callable[[EventHandler], Awaitable[AgentResult]]


def _sse(name: str, data: object) -> ServerSentEvent:
    return ServerSentEvent(data=data, event=name)


def _progress(event: AgentEvent) -> ServerSentEvent:
    match event:
        case StepStarted():
            return _sse("step", StepData(step=event.step, max_steps=event.max_steps))
        case SearchFinished():
            hits = [
                HitData(chunk_id=h.chunk.id, document_id=h.chunk.document_id, score=h.score)
                for h in event.call.hits
            ]
            search = SearchData(
                step=event.step,
                query=event.call.query,
                document_id=event.call.document_id,
                hits=hits,
            )
            return _sse("search", search)
        case AnswerRejected():
            return _sse("rejected", RejectedData(step=event.step, problems=event.problems))


async def _answer_event(result: AgentResult, session: AsyncSession) -> ServerSentEvent:
    """The final event: every citation gets its document title and its place in the text."""
    chunks = {h.chunk.id: h.chunk for call in result.searches for h in call.hits}
    cited = [chunks[c.chunk_id] for c in result.answer.citations]  # verified: all were provided
    titles = await document_titles(session, {chunk.document_id for chunk in cited})
    citations: list[CitationData] = []
    for citation, chunk in zip(result.answer.citations, cited, strict=True):
        span = locate_quote(chunk.text, citation.quote)
        if span is not None:
            start, end = chunk.start + span[0], chunk.start + span[1]
            quote = chunk.text[span[0] : span[1]]
        else:
            start, end, quote = chunk.start, chunk.end, citation.quote
        citations.append(
            CitationData(
                document_id=chunk.document_id,
                document_title=titles.get(chunk.document_id, ""),
                chunk_id=chunk.id,
                quote=quote,
                start=start,
                end=end,
            )
        )
    return _sse(
        "answer",
        AnswerData(
            status=result.status,
            found=result.answer.found,
            answer=result.answer.answer,
            citations=citations,
            steps=result.steps,
            searches=len(result.searches),
        ),
    )


def _llm_error(exc: LLMError) -> ErrorData:
    """What the client may know. Details (keys, models, provider text) stay in the log."""
    match exc:
        case LLMRateLimitError():
            return ErrorData(code="llm_rate_limited", message="The model is rate limited; retry.")
        case LLMRefusalError():
            return ErrorData(code="llm_refused", message="The model declined to answer.")
        case LLMTruncatedError():
            return ErrorData(code="llm_truncated", message="The answer was cut off; retry.")
        case LLMInvalidOutputError():
            return ErrorData(code="llm_invalid_output", message="The model's reply was unusable.")
        case _:
            return ErrorData(code="llm_unavailable", message="The model is unavailable.")


async def stream_answer(run: AgentRunner, session: AsyncSession) -> AsyncGenerator[ServerSentEvent]:
    """Run the agent in a task and relay its events; whatever happens, the last event is `done`.

    A provider failure becomes an `error` event (the 200 status is long sent). If the client
    disconnects, this generator is closed and the agent task is cancelled with it; a model call
    already in flight in its worker thread still finishes, but nothing follows it.
    """
    queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue()

    async def worker() -> AgentResult:
        try:
            return await run(queue.put_nowait)
        finally:
            queue.put_nowait(None)  # wakes the relay loop, success or failure

    task = asyncio.create_task(worker())
    try:
        try:
            while (event := await queue.get()) is not None:
                yield _progress(event)
            result = await task  # raises what the agent raised
            yield await _answer_event(result, session)
        except LLMError as exc:
            log.warning("LLM failure during /ask: %r", exc, exc_info=True)
            yield _sse("error", _llm_error(exc))
        except Exception:
            log.exception("unexpected failure during /ask")
            yield _sse("error", ErrorData(code="internal_error", message="Something went wrong."))
        yield _sse("done", DoneData())
    finally:
        if not task.done():
            task.cancel()
            # wait() neither re-raises the task's CancelledError nor swallows ours: if this
            # generator is itself being cancelled meanwhile, that cancellation still propagates.
            await asyncio.wait({task})
        if not task.cancelled():
            task.exception()  # mark as retrieved: it was reported above, or nobody is listening


@router.post("/ask", response_class=EventSourceResponse, dependencies=[Depends(limit_asks)])
async def ask(
    body: AskRequest,
    session: SessionDep,
    client: AnthropicDep,
    embed_query: QueryEmbedderDep,
    settings: SettingsDep,
) -> AsyncIterator[ServerSentEvent]:
    # Nothing to search means the model could only say so, at the price of two or three calls.
    searchable = await has_chunks(session, body.document_id)
    # Also ends the transaction that started with require_document: no connection stays checked
    # out while we wait for the model.
    await session.commit()
    if not searchable:
        yield _sse("answer", AnswerData(**NOTHING_TO_SEARCH))
        yield _sse("done", DoneData())
        return

    def run(on_event: EventHandler) -> Awaitable[AgentResult]:
        return run_agent(
            session,
            body.question,
            document_id=body.document_id,
            embed_query=embed_query,
            client=client,
            settings=settings,
            on_event=on_event,
        )

    async for event in stream_answer(run, session):
        yield event


# --- application -------------------------------------------------------------------------------


async def rate_limited_handler(request: Request, exc: Exception) -> JSONResponse:
    limited = cast(RateLimited, exc)
    return JSONResponse(
        status_code=429,
        content={"detail": limited.message, "code": limited.code},
        headers={"Retry-After": str(limited.retry_after)},
    )


def create_app(settings: Settings | None = None, *, clock: Clock = time.time) -> FastAPI:
    """The application. Raises ConfigurationError (the process does not start) when the settings
    would serve production without an access code. `clock` is for tests of the limits."""
    settings = settings or get_settings()
    check_serving_config(settings)
    if configured_code(settings) is None:
        log.warning("No DOC_QA_ACCESS_CODE: every endpoint is open to anyone who can reach it.")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        async with AsyncExitStack() as stack:  # closes in reverse order, even if startup fails
            engine = make_engine(settings)
            stack.push_async_callback(engine.dispose)
            client = anthropic.Anthropic()
            stack.callback(client.close)
            app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
            app.state.anthropic = client
            yield

    production = settings.environment == "production"
    app = FastAPI(
        title="doc-qa-api",
        lifespan=lifespan,
        max_body_size=settings.max_request_bytes,
        # No interactive docs or schema for strangers to read on a deployment
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    frontend = resolve_frontend_dir(settings)  # raises if configured but not built
    public = frozenset({HEALTH_PATH}) if production else frozenset({HEALTH_PATH}) | DOCS_PATHS
    files = public_paths(frontend) if frontend is not None else frozenset[str]()
    public |= files  # the page that asks for the code must load without it
    app.add_middleware(AccessMiddleware, code=configured_code(settings), public_paths=public)
    app.state.settings = settings
    app.state.limits = Limits.from_settings(settings, clock)
    app.add_exception_handler(RateLimited, rate_limited_handler)
    app.include_router(public_router)
    app.include_router(router)
    if frontend is not None:
        # Low-priority routes: every API route wins over a file of the same name. No fallback:
        # this UI has no client-side routes, and serving index.html for an unknown path would turn
        # a mistyped URL into a 200 page. The directory was already checked by
        # resolve_frontend_dir; check_dir=True also makes app.frontend's own check unconditional
        # (its "auto" skips it when FASTAPI_ENV=development).
        app.frontend("/", directory=frontend, fallback=None, check_dir=True)
        app.add_middleware(FrontendCacheMiddleware, paths=files)
    return app


app = create_app()
