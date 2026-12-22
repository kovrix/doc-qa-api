# doc-qa-api

"Ask your document" API: upload a document, ask questions, get answers with citations.

## Setup
    uv sync
    ant auth login          # or: export ANTHROPIC_API_KEY=...  (never commit it)

Embeddings use Voyage: `export VOYAGE_API_KEY=...` (key from dash.voyageai.com; not read from `.env` by the SDK).

Settings (env or `.env`): `DOC_QA_LLM_MODEL` (default `claude-haiku-5-5`), `DOC_QA_LLM_MAX_TOKENS` (default 2048),
`DOC_QA_EMBEDDING_MODEL` (`voyage-4-lite`), `DOC_QA_EMBEDDING_DIM` (1024), `DOC_QA_EMBEDDING_BATCH_SIZE` (128).

## Database (Postgres 17 + pgvector)
    cp .env.example .env     # skip if .env exists; set a real POSTGRES_PASSWORD
    docker compose up -d     # image pgvector/pgvector:1.0.0-pg17, bound to 127.0.0.1 only
    docker compose ps        # wait for "healthy"

`DOC_QA_DATABASE_URL` (async URL, `postgresql+asyncpg://...`) is read by `Settings`; the
`POSTGRES_*` variables are for docker compose. Keep the credentials in both in sync.

## HTTP API
    uv run fastapi dev src/doc_qa_api/api.py     # http://127.0.0.1:8000, docs at /docs

One engine and one Anthropic client are created at startup and closed on shutdown; credentials
as in Setup, plus the database from the section above.

| Request | Result |
|---|---|
| `POST /documents` `{"title", "text"}` | 201 with `{id, title, created_at, chunks}`; 422 on a blank title or text, 413 above `DOC_QA_MAX_REQUEST_BYTES` (default 500000), 502/503 if the embedding provider fails (nothing is stored) |
| `GET /documents` | the documents, newest first, with chunk counts |
| `GET /documents/{id}` | the document with its `text` (rebuilt from the chunks); 404 if unknown |
| `DELETE /documents/{id}` | 204 (its chunks go with it); 404 if unknown |
| `POST /ask` `{"question", "document_id"?}` | `text/event-stream`; 422 on an empty question, 404 on an unknown `document_id` (both before the stream starts) |

`POST /ask` streams these events; the last one is always `done`. Try it with
`curl -N localhost:8000/ask -H 'content-type: application/json' -d '{"question": "..."}'`.

| Event | Data |
|---|---|
| `step` | `{step, max_steps}`: the model is being called |
| `search` | `{step, query, document_id, hits: [{chunk_id, document_id, score}]}`: what the model received |
| `rejected` | `{step, problems}`: a draft answer failed citation verification (the agent may retry) |
| `answer` | `{status, found, answer, citations, steps, searches}` with `status` one of `answered`, `not_found`, `unverified`, `step_limit`; empty `answer` unless answered or not found |
| `error` | `{code, message}`: a model failure ended the run. The HTTP status is already 200 by then; details stay in the server log |
| `done` | `{}` |

Each citation is `{document_id, document_title, chunk_id, quote, start, end}`: `start`/`end` are a
half-open character span in the text **as it was uploaded**, so `text[start:end] == quote` and a UI
can highlight it. A character is a Unicode code point (Python `str` index): an emoji counts as one,
so a JavaScript client must not use `String.slice` (UTF-16 units) and should split with `Array.from`. If a quote only matched after Unicode normalisation it has no exact offset: the
span is then the whole chunk and `quote` is the model's wording.

Closing the connection cancels the agent run; a model call already in flight still finishes.

When there is nothing to search (no chunks at all, or none in the requested document) the stream is
just `answer` (`not_found`, `steps: 0`) and `done`: the model is not called. No database
connection is held while the model thinks; the session is committed after the lookup and after
every search.

## Known limitations
- **Citations are checked for existence, not for support.** `verify_citations` proves that every
  cited chunk was provided and every quote appears verbatim in it. It does not prove that each
  claim in the answer rests on those quotes: the model can add a true-sounding sentence (say, a
  ranking of rivers by length) that no citation covers. Treat the answer text as the model's
  words and the citations as the evidence it chose to show.
- Sentence splitting is naive (abbreviations like "e.g." end a sentence), see `chunking.py`.

## Web UI
React + Vite + TypeScript in `web/` (see `web/README.md`): documents with upload and delete, a
question box with live progress, answers with citations, and a document viewer that highlights the
cited passage. In development the Vite proxy forwards `/api` to the backend, so no CORS setup.

    uv run fastapi dev src/doc_qa_api/api.py      # backend, :8000
    cd web && npm install && npm run dev            # UI, :5173
    uv run python scratch/demo_server.py            # optional: fake model and embeddings, no keys

`GET /documents/{id}` returns `{id, title, created_at, chunks, text}`. The text is rebuilt from the
stored chunks (the original is not kept), so citation offsets are exact; whitespace-only stretches
that ingestion dropped come back as spaces.

## Search notes
- Cosine distance (`<=>`) matches the HNSW index (`vector_cosine_ops`); score = 1 - distance.
- While the corpus is small, Postgres uses a sequential scan (exact), and a filter by document
  goes through the btree on `document_id` plus an exact sort: no approximation involved.
- Once the corpus grows, HNSW takes over and is approximate. A filtered HNSW search can return
  fewer rows than exist; pgvector's iterative scan reduces this but stops after
  `hnsw.max_scan_tuples` (20000). Measure the filtered recall on real data at that point.
- `hnsw.ef_search` comes from `DOC_QA_HNSW_EF_SEARCH` (default 40) and is set per query.

## Checks
    uv run ruff check . && uv run pyright && uv run pytest

## Manual real API call (costs money)
    uv run python scratch/real_call.py
