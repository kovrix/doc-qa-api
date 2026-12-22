# Deployment

One Docker image holds the API and the built web UI: one service, one origin, no CORS. It runs on
Render (Web Service, Docker runtime) with the database on Neon.

## The image

    docker build -t doc-qa-api .
    docker run --rm -p 8000:10000 \
      -e DOC_QA_DATABASE_URL=... -e DOC_QA_ACCESS_CODE=... \
      -e ANTHROPIC_API_KEY=... -e VOYAGE_API_KEY=... doc-qa-api

- **Two stages.** `node:24-slim` runs `npm ci && npm run build` with `VITE_API_URL` unset, so the UI
  calls `/documents` and `/ask` on its own origin. `python:3.14-slim` runs
  `uv sync --frozen --no-dev --no-editable` and takes the finished `web/dist`. The process runs as
  an unprivileged user (uid 10001).
- **Production by default.** The image sets `DOC_QA_ENVIRONMENT=production` and
  `DOC_QA_FRONTEND_DIR=web/dist`, so a forgotten variable cannot open the API: without a strong
  `DOC_QA_ACCESS_CODE` the container exits with code 1 within a second, before it touches the
  database. No secret is baked in; everything comes from the environment at run time.
- **`docker/start.sh`**, the start command: 1. check the settings; 2. `alembic upgrade head`,
  retried up to `MIGRATION_ATTEMPTS` times (default 5, `MIGRATION_RETRY_SECONDS` apart, default 5)
  because a serverless database may still be waking up; 3. `exec uvicorn` on `0.0.0.0:$PORT` (the
  image defaults to 10000, Render's own default). One process, no `--workers`: the rate-limit
  counters live in memory. `docker stop` ends it cleanly in about a second.
- **`.dockerignore`** keeps `.env`, `.git`, `.claude/`, `scratch/`, `tests/`, `node_modules` and
  local caches out of the build context. `README.md` must stay in it: `pyproject.toml` names it and
  `uv` reads it when it builds the project. `tests/test_docker_files.py` guards all of this.
- `HEALTHCHECK` calls `/health`, which needs no code and touches nothing.

The UI files are served by FastAPI's `app.frontend("/", directory=...)`, registered as low-priority
routes, so an API route always wins over a file of the same name. There is no SPA fallback (the UI
has no client-side routes): an unknown path is a 404, not `index.html` with a 200. `app.frontend`
sets no `Cache-Control`, so a small middleware adds it: `immutable` for the hashed files under
`assets/`, `no-cache` for `index.html` and the favicon. If `DOC_QA_FRONTEND_DIR` is set but not
built, the app refuses to start instead of serving a blank page.

## Neon (the database)

1. **Project.** Postgres 17 (as the local image), a region next to the Render region. A separate
   database for this app (e.g. `doc_qa`).
2. **Direct connection string.** In the *Connect* dialog turn *Connection pooling* **off**, so the
   host has no `-pooler`. Neon's pooler is PgBouncer in transaction mode, made for serverless
   functions; this service is one long-running process with its own pool (`DOC_QA_DB_POOL_SIZE`,
   5), and migrations want a plain connection.
3. **The URL form.** asyncpg understands `ssl=require`, not `sslmode=require`, and has no
   `channel_binding`. Neon shows `postgresql://...?sslmode=require&channel_binding=require`, which
   crashed the first deploy with `connect() got an unexpected keyword argument 'sslmode'`.
   `Settings` now converts such a string itself (driver, `sslmode` to `ssl`, `channel_binding`
   dropped) and logs a warning that says so, without the URL. `scratch/check_database.py --convert`
   shows the result.
4. **Check it before deploying** (read-only, prints no secret):

       export DOC_QA_DATABASE_URL="$(pbpaste)"
       uv run python scratch/check_database.py

   It reports the connection and how long the first one takes, TLS, the server version, whether
   pgvector is available and the role may create it, and whether the migrations ran.
5. **Dress rehearsal.** Run the image against Neon: the start script migrates (tables and
   `CREATE EXTENSION vector`), then serves.

On the Free plan the compute suspends after 5 minutes without activity and cannot be kept awake, so
the first query after a quiet period is slower. `pool_pre_ping=True` replaces the dead pooled
connection, and `start.sh` retries the migration. pgvector, HNSW indexes included, is available on
the Free plan. Never run `alembic downgrade` on this database: the first migration's downgrade
drops the `vector` extension.

## Render

Set it up as a Web Service from the repository with the Docker runtime and health check path
`/health`. Environment, entered in the panel only (never in the repository or a chat):
`DOC_QA_DATABASE_URL`, `DOC_QA_ACCESS_CODE`, `ANTHROPIC_API_KEY` (use a dedicated key, in its own
Console workspace with a spending limit), `VOYAGE_API_KEY`, and
`DOC_QA_CLIENT_IP_HEADER=cf-connecting-ip`: Render's public services sit behind Cloudflare, which
writes that header on every request. Run a single instance.

## What was measured

All of it on 2026-12-22, one run each.

- **Cold start, emulated.** Image run with `--cpus 0.1 --memory 512m` (Render's description of a
  free instance): ready after 110 s, 169 MiB of 512 MiB in use afterwards. Where the time goes at
  that CPU limit: `import anthropic` 54 s, `import voyageai` 23 s, a no-op `alembic upgrade head`
  22 s, the separate settings check 13 s. The real wake-up time of this service on Render has not
  been measured. For scale: `task-tracker-api`, a lighter service on the same kind of instance,
  took 63 s to answer its first request after sleeping.
- **The live service**, checked from outside with the access code:
  - `/health` 200 in 0.15 s; the page and hashed assets served with the intended cache headers;
  - without the code every other path, `/docs` and a broken JSON body included, answers 401; with
    it `/openapi.json` is 404 (not served in production);
  - one question, two searches, answered in 3.57 s. The events arrived as the agent worked, not in
    one piece: `step` at 0.13 s, `search` at 1.46 s and 1.64 s, `answer` and `done` at 3.57 s;
  - the three citations of that answer, checked against `GET /documents/{id}` on the production
    database: `text[start:end] == quote` for all of them.

## Checklist after a deploy

1. The page loads and asks for the code; a wrong code is refused with an explanation.
2. Upload a document, ask a question, get an answer with citations; a click on a citation opens
   the document with the passage highlighted.
3. The stream arrives as events: `curl -sN` the endpoint and timestamp each line; the `step` and
   `search` lines must not all share one timestamp.
4. Optional, costs about half a cent: with the database still empty, send 11 questions with
   different forged `CF-Connecting-IP` values. An 11th answer of 429 means the header cannot be
   forged (Cloudflare overwrites it).
