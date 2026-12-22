# Architecture

## Components

One container, one process. The same FastAPI app serves the API and the built React UI.

```mermaid
flowchart LR
    B["Browser<br/>React UI"] -->|HTTPS| CF["Cloudflare edge<br/>(Render)"]
    CF --> MW

    subgraph S["Render: one Docker container, one uvicorn process"]
        MW["Middleware<br/>access code, cache headers"] --> R["FastAPI routes<br/>documents, ask (SSE)"]
        MW -.->|public files| UI["Static UI files<br/>web/dist"]
        R --> L["Rate limits<br/>per IP and per day, in memory"]
        R --> AG["Agent loop<br/>search_documents / submit_answer"]
    end

    AG -->|embed query| V["Voyage<br/>voyage-4-lite, 1024 dims"]
    AG -->|messages + tools| C["Claude<br/>claude-haiku-5-5"]
    AG -->|top-k by cosine distance| DB[("Neon Postgres 17<br/>pgvector, HNSW")]
    R -->|documents, chunks| DB
```

## One question, step by step

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant A as FastAPI + agent loop
    participant V as Voyage
    participant P as Postgres + pgvector
    participant C as Claude

    U->>A: POST /ask {question}, Bearer code
    A->>A: access code, rate limits, document exists?
    A-->>U: 200, text/event-stream
    loop until submit_answer, at most 4 steps
        A-->>U: event: step
        A->>C: history + tools
        alt Claude calls search_documents
            A->>V: embed the query
            A->>P: nearest chunks by cosine distance
            P-->>A: chunks with ids
            A-->>U: event: search
        else Claude calls submit_answer
            A->>A: verify citations: ids, verbatim quotes
            alt every citation checks out
                A-->>U: event: answer (with offsets), then done
            else a citation does not
                A-->>U: event: rejected
                Note over A,C: the problems go back to Claude as a tool error
            end
        end
    end
```

## Ingestion

`POST /documents` → `split_text` → embed the chunks → store.

- **Chunking** (`chunking.py`, pure and dependency-free): cut at paragraph breaks first, then
  sentence ends; a sentence longer than the limit is cut hard. At most 1,000 characters per chunk;
  neighbouring chunks share a tail made of whole pieces (up to 150 characters), so a thought is
  not cut in half at a boundary. Every chunk records its `start`/`end` in the original text, and
  `text[start:end] == chunk.text` is a tested invariant, including on random texts.
- **Embeddings** (`embeddings.py`): Voyage `voyage-4-lite`, 1,024 dimensions, `input_type`
  `document` for chunks and `query` for questions, batched. The model and the dimension are
  settings; the column type must match the dimension (a mismatch is reported as
  `EmbeddingDimensionError`, not discovered later in pgvector).
- Embedding runs **before** anything touches the database, so a provider failure leaves no
  half-created document, and a slow network call never holds a transaction. Chunks that are only
  whitespace are dropped.

## Storage and search

Two tables: `documents` (`id`, `title`, `created_at`) and `chunks` (`id`, `document_id` with
`ON DELETE CASCADE`, `index`, `text`, `start`, `end`, `embedding vector(1024)`), with an HNSW index
(`m=16`, `ef_construction=64`, `vector_cosine_ops`).

- Cosine distance (`<=>`) matches the index's operator class; score = 1 - distance.
- While the corpus is small, Postgres uses a sequential scan (exact), and a filter by document
  goes through the btree on `document_id` plus an exact sort: no approximation involved.
- Once the corpus grows, HNSW takes over and is approximate. A filtered HNSW search can return
  fewer rows than exist; pgvector's iterative scan reduces this but stops after
  `hnsw.max_scan_tuples` (20,000). The filtered recall should be measured on real data at that
  point. Tests on a real Postgres show both behaviours: with the iterative scan off a filtered
  query returned 1 of 30 rows, with it on 30 of 30.
- `hnsw.ef_search` comes from `DOC_QA_HNSW_EF_SEARCH` (default 40) and is set per query, so the
  result does not depend on the session.

## The agent

A hand-written loop (`agent.py`), not a framework: call the model, run the tools it asks for, send
the results back, repeat, with a step limit (4).

- Two tools. `search_documents(query, document_id?)` runs the embedding and the search.
  `submit_answer` is the only way to finish: its input is validated as the `Answer` schema
  (`answer`, `citations[{chunk_id, quote}]`, `found`) and then checked in code.
- **Citation check** (`verify_citations`): every cited `chunk_id` was really returned by a search
  in this run, every quote is non-empty and appears verbatim in that very chunk (after Unicode and
  whitespace normalisation), and `found` agrees with the presence of citations. A rejected draft
  goes back as an `is_error` tool result with the concrete problems; if the model cannot fix it
  within the step limit the status is `unverified` and the answer is empty. An invented answer is
  never returned.
- Everything the model sends is validated as external input; everything a tool returns (document
  text) is treated as untrusted data.
- The agent knows nothing about HTTP. It reports progress through an `on_event` callback; the web
  layer turns that into server-sent events and cancels the run when the client disconnects.
- The session is committed after every search, so no database connection is held while the model
  thinks.

## Frontend

React 19 + Vite + TypeScript. The SSE parser is a pure function (`parseSseChunk`) tested against
events cut into pieces, several events in one piece, keep-alive comments, `\r\n` split across
pieces, and Cyrillic cut in the middle of a byte sequence. `POST /ask` is read through `fetch`,
because `EventSource` only does GET. A reducer models every screen state: running, answered,
`not_found`, `unverified`, `step_limit`, an `error` event, a dropped connection, a refusal before
the stream. A click on a citation opens the document and highlights `[start, end)`.
