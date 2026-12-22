# doc-qa-api

"Ask your document" API: upload a document, ask questions, get answers with citations.

## Setup
    uv sync
    ant auth login          # or: export ANTHROPIC_API_KEY=...  (never commit it)

Embeddings use Voyage: `export VOYAGE_API_KEY=...` (key from dashboard.voyageai.com; not read from `.env` by the SDK).

Settings (env or `.env`): `DOC_QA_LLM_MODEL` (default `claude-haiku-5-5`), `DOC_QA_LLM_MAX_TOKENS` (default 2048),
`DOC_QA_EMBEDDING_MODEL` (`voyage-4-lite`), `DOC_QA_EMBEDDING_DIM` (1024), `DOC_QA_EMBEDDING_BATCH_SIZE` (128).

## Database (Postgres 17 + pgvector)
    cp .env.example .env     # skip if .env exists; set a real POSTGRES_PASSWORD
    docker compose up -d     # image pgvector/pgvector:1.0.0-pg17, bound to 127.0.0.1 only
    docker compose ps        # wait for "healthy"

The engine uses `pool_pre_ping=True`: a pooled connection is tested before it is handed out, so a
database that closes idle connections (Neon) does not fail the first request after a quiet period.
It cannot help the first connection when the database is still waking up; that one has to wait.

`DOC_QA_DATABASE_URL` (async URL, `postgresql+asyncpg://...`) is read by `Settings`; the
`POSTGRES_*` variables are for docker compose. Keep the credentials in both in sync.

## HTTP API
    uv run fastapi dev src/doc_qa_api/api.py     # http://127.0.0.1:8000, docs at /docs

One engine and one Anthropic client are created at startup and closed on shutdown; credentials
as in Setup, plus the database from the section above.

| Request | Result |
|---|---|
| `GET /health` | `{"status": "ok"}`; the only endpoint that needs no access code |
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

## Protection before deploying
Without it anyone who knows the address can spend your Anthropic and Voyage money and delete
documents. Four layers, from the outside in:

1. **Who may call.** One shared access code, sent as `Authorization: Bearer <code>` to every
   endpoint except `GET /health`. Give it to the people you show the project to. It is compared with
   `secrets.compare_digest` by a middleware that runs before routing and before the body is read,
   so a stranger gets 401 for everything: broken JSON and unknown paths included, never a 422/404
   that would reveal the API's shape. In production `/docs`, `/redoc` and `/openapi.json` are not
   served at all.
   Generate one: `python -c "import secrets; print(secrets.token_urlsafe(24))"`.
2. **How often.** Per client IP, sliding window, answered with `429` and a `Retry-After` header:
   `POST /ask` 10 per minute, `POST /documents` 5 per hour.
3. **How much in total.** A cap on `POST /ask` for the whole service per UTC day (default 200),
   because the code can travel further than you intended. The reply is a `429` whose `Retry-After`
   runs to UTC midnight and whose body has `"code": "daily_limit"` (per-IP refusals say
   `"rate_limited"`).
4. **The last line.** A spending limit in the Anthropic Console, and a dedicated, revocable API key
   for the deployment (`ANTHROPIC_API_KEY` in the platform's environment instead of `ant auth
   login`). Voyage's free tier has a hard request limit: two visitors at once can already get a
   503 on upload, so check your limits before a demo.

| Setting (env) | Default | Meaning |
|---|---|---|
| `DOC_QA_ENVIRONMENT` | `development` | `production` **refuses to start** without a strong access code |
| `DOC_QA_ACCESS_CODE` | unset | the code; in production at least 16 characters. Unset in development means no access control (a warning is logged) |
| `DOC_QA_CLIENT_IP_HEADER` | unset | header with the client IP behind a proxy, e.g. `cf-connecting-ip` |
| `DOC_QA_RATE_LIMIT_ASK` / `_WINDOW_SECONDS` | 10 / 60 | questions per IP per window |
| `DOC_QA_RATE_LIMIT_UPLOAD` / `_WINDOW_SECONDS` | 5 / 3600 | uploads per IP per window |
| `DOC_QA_DAILY_ASK_LIMIT` | 200 | questions per UTC day, all clients together |

Things to know:
- **The counters live in this process's memory.** A restart resets every limit and the daily cap, so
  a crash loop or a redeploy hands out fresh budgets, and running several worker processes would
  give each its own counters. Run one process, or move the counters to Redis (as `task-tracker-api`
  does) before scaling out. The limiter remembers at most 10,000 clients and forgets the oldest.
- **Behind a proxy every client looks like the proxy** unless `DOC_QA_CLIENT_IP_HEADER` is set; the
  header is ignored otherwise, because a client could invent any address and dodge the limits. Set
  it only when *every* request passes through a proxy that overwrites that header (Cloudflare does
  for `cf-connecting-ip`); a value that is not an IP address is ignored.
- **Everyone with the code can delete any document.** There are no users, so no isolation. Keep
  the texts you show somewhere else so you can upload them again.
- **Uploads have no daily cap**, only the per-IP limit. That is enough for a demo as long as
  Anthropic and Voyage have spending limits set on their side.
- **On a free Render instance the service sleeps, and waking it resets the counters**, the daily
  cap included. This makes the spending limit in the Anthropic Console mandatory, not optional.
- Requests refused with 401, 404 or 422 do not use up anyone's budget, and a request over its own
  per-IP limit does not eat the daily cap.
- The code is typed into the web UI and kept in `sessionStorage` (it is never baked into the
  frontend build, where everyone could read it). Like any token in the browser, a script injected
  into the page could read it.

## Docker
One image holds the API and the built web UI (a single service, one origin, no CORS).

    docker build -t doc-qa-api .
    docker run --rm -p 8000:10000 \
      -e DOC_QA_DATABASE_URL=... -e DOC_QA_ACCESS_CODE=... \
      -e ANTHROPIC_API_KEY=... -e VOYAGE_API_KEY=... doc-qa-api

- **Two stages.** `node:24-slim` runs `npm ci && npm run build` (with `VITE_API_URL` unset, so the
  UI calls `/documents` and `/ask` on its own origin); `python:3.14-slim` runs
  `uv sync --frozen --no-dev --no-editable` and takes the finished `web/dist`. The project is
  installed into `.venv`, the process runs as an unprivileged user (uid 10001).
- **Production by default.** The image sets `DOC_QA_ENVIRONMENT=production` and
  `DOC_QA_FRONTEND_DIR=web/dist`, so a forgotten variable cannot open the API: without a strong
  `DOC_QA_ACCESS_CODE` the container exits with code 1 within a second, before it touches the
  database. No secret is baked in: everything comes from the environment at run time.
- **`docker/start.sh`** (the start command): 1. check the settings; 2. `alembic upgrade head`,
  retried up to `MIGRATION_ATTEMPTS` times (default 5, `MIGRATION_RETRY_SECONDS` apart, default 5)
  because a serverless database may still be waking up; 3. `exec uvicorn` on `0.0.0.0:$PORT`
  (the image defaults to 10000, Render's own default; a platform may set another). **One process, no `--workers`**: the limit counters live
  in memory. `docker stop` ends it cleanly in about a second.
- **`.dockerignore`** keeps `.env`, `.git`, `.claude/`, `scratch/`, `tests/`, `node_modules` and local
  caches out of the build context. `README.md` must stay in it: `pyproject.toml` names it and `uv`
  reads it when it builds the project. `tests/test_docker_files.py` guards all of this.
- `HEALTHCHECK` calls `/health`, which needs no code and touches nothing.

Deploying (Render Web Service from the repository with the Docker runtime, health check path
`/health`; database on Neon, see below):
- **Neon URL:** `postgresql+asyncpg://USER:PASSWORD@HOST/DB?ssl=require`: asyncpg understands
  `ssl=require`, not `sslmode=require`. Use the direct host, not the `-pooler` one. Neon shows
  `postgresql://...?sslmode=require&channel_binding=require`, which crashed the first deploy with
  `connect() got an unexpected keyword argument 'sslmode'`; `Settings` now converts such a string
  itself (driver, `sslmode` to `ssl`, `channel_binding` dropped) and logs a warning that says so,
  without the URL.
- **Environment (the panel, never the chat or the repository):** `DOC_QA_DATABASE_URL`,
  `DOC_QA_ACCESS_CODE`, `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`, and
  `DOC_QA_CLIENT_IP_HEADER=cf-connecting-ip` only if the traffic really passes through a proxy that
  sets that header (see the protection section). Use a dedicated Anthropic key with a spending
  limit in the Console.
- Run a single instance. The first request after the service wakes is slow, and waking resets the
  limit counters.

### Neon (the database)
1. **Project.** Create one in the Neon console: Postgres 17 (as the local image), a region next to
   the Render region (every query crosses that distance). Create a separate database for this
   app (e.g. `doc_qa`) in it.
2. **Direct connection string.** In the project's *Connect* dialog pick the branch, database and
   role, and turn *Connection pooling* **off**, so the host has no `-pooler`. Neon's pooler is
   PgBouncer in transaction mode, made for serverless functions; this service is one long-running
   process with its own pool (`DOC_QA_DB_POOL_SIZE`, 5), and migrations want a plain connection.
3. **Convert it (optional).** The app accepts the string as Neon shows it, but you can see the
   result: `uv run python scratch/check_database.py --convert --copy` asks for the string with the
   input hidden, prints what it changed with the password masked, and puts it on the macOS
   clipboard. (Without `--copy` it prints the full URL.)
4. **Check it** before deploying (read-only, prints no secret):

        export DOC_QA_DATABASE_URL="$(pbpaste)"
        uv run python scratch/check_database.py

   It reports the connection and how long the first one takes (a suspended compute is slower to
   answer), TLS, the server version, whether pgvector is available and the role may create it, and
   whether the migrations ran. Exit code 1 means a problem.
5. **Dress rehearsal.** Run the image against Neon: the start script migrates, which creates the
   tables and `CREATE EXTENSION vector`, then serves.

        docker run --rm -p 8000:10000 -e DOC_QA_DATABASE_URL -e DOC_QA_ACCESS_CODE=... doc-qa-api

6. **Render.** Paste the same URL into the service's `DOC_QA_DATABASE_URL` in the panel.

Good to know: on the Free plan the compute suspends after 5 minutes of inactivity and cannot be
kept awake, so the first query after a quiet period is slower (`pool_pre_ping` replaces the dead
pooled connection; `start.sh` retries the migration). pgvector, including HNSW indexes, is
available on the Free plan. Never run `alembic downgrade` on this database: the first migration's
downgrade drops the `vector` extension. If a connection string leaks, reset the role's password in
the console.

## Web UI
React + Vite + TypeScript in `web/` (see `web/README.md`): documents with upload and delete, a
question box with live progress, answers with citations, and a document viewer that highlights the
cited passage. In development the Vite proxy forwards `/api` to the backend, so no CORS setup.

    uv run fastapi dev src/doc_qa_api/api.py      # backend, :8000
    cd web && npm install && npm run dev            # UI, :5173
    uv run python scratch/demo_server.py            # optional: fake model and embeddings, no keys

### One service: the API serves the built UI
For a deployment the API process serves the web UI itself: one domain, no CORS, and the client IP
the rate limits see is the real one.

    cd web && npm ci && npm run build && cd ..                  # builds web/dist
    DOC_QA_FRONTEND_DIR=web/dist uv run uvicorn doc_qa_api.api:app --host 0.0.0.0 --port 8000

- The files are served by FastAPI's `app.frontend("/", directory=...)`, which registers them as
  low-priority routes: the API keeps its root paths (`/documents`, `/ask`, `/health`) and a route
  always wins over a file of the same name. There is no SPA fallback (this UI has no client-side
  routes), so an unknown path is a 404, not `index.html` with a 200. The build calls those root
  paths on its own origin (in development Vite uses `/api` through its proxy instead).
- **Which files are public.** The access middleware would block the page that asks for the code,
  so the public paths are exactly the files found in `DOC_QA_FRONTEND_DIR` at startup (no
  directories, no hidden files). Every other path, a guess at a file included, still needs the
  code; unknown paths answer 401, not 404. The bundle contains no secret: the code is typed by a
  person, never built in.
- **Caching.** `app.frontend` sets no `Cache-Control`, so a small middleware adds it: `assets/*`
  have content hashes in their names and are sent `immutable` for a year; `index.html` and the
  favicon are `no-cache`, so a new deploy shows up at once.
- If `DOC_QA_FRONTEND_DIR` is set but has no `index.html` (the build step was skipped) the app
  refuses to start instead of serving a blank page. Unset, it serves the API only.
- On a platform set `DOC_QA_ENVIRONMENT=production`, `DOC_QA_ACCESS_CODE`, `DOC_QA_FRONTEND_DIR`,
  `DOC_QA_DATABASE_URL`, `ANTHROPIC_API_KEY` and `VOYAGE_API_KEY`; run `alembic upgrade head` before
  the first start, run one worker process (the limit counters are per process), and use
  `/health` as the health check (it needs no code and touches nothing).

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
