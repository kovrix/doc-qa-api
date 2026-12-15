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
