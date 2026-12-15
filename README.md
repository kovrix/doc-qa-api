# doc-qa-api

"Ask your document" API: upload a document, ask questions, get answers with citations.

## Setup
    uv sync
    ant auth login          # or: export ANTHROPIC_API_KEY=...  (never commit it)

Embeddings use Voyage: `export VOYAGE_API_KEY=...` (key from dash.voyageai.com; not read from `.env` by the SDK).

Settings (env or `.env`): `DOC_QA_LLM_MODEL` (default `claude-haiku-5-5`), `DOC_QA_LLM_MAX_TOKENS` (default 2048),
`DOC_QA_EMBEDDING_MODEL` (`voyage-4-lite`), `DOC_QA_EMBEDDING_DIM` (1024), `DOC_QA_EMBEDDING_BATCH_SIZE` (128).

## Checks
    uv run ruff check . && uv run pyright && uv run pytest

## Manual real API call (costs money)
    uv run python scratch/real_call.py
