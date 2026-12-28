# doc-qa-api

Ask questions about your own documents and get answers you can check: every citation is verified
against the source text in code, and a click on it opens the document with the passage
highlighted. A FastAPI service with a tool-using Claude agent over Postgres + pgvector, plus a React UI;
a portfolio project, built for a demo audience of a few people, not for scale.

**Live demo: https://doc-qa-api-j22m.onrender.com/** (access code on request). It runs on a free
Render instance, so the first request after a quiet period can take a minute or more.

The interface is available in English and Ukrainian (a UK | EN switch in the header; it follows the
browser language until you choose).

![An answer with its citations](docs/screenshot-answer-en.jpg)

![A click on a citation opens the document with the passage highlighted](docs/screenshot-viewer-en.jpg)

## How it works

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

Documents are cut into overlapping chunks, embedded with Voyage and stored in Postgres with an HNSW
index. The agent decides whether to search and with which queries, and can only finish through a
tool whose input is validated and then checked against the chunks it actually received. The same
process serves the built React UI, so there is one service and one origin. More in
[docs/architecture.md](docs/architecture.md).

## Decisions and trade-offs

- **A tool-using agent instead of a fixed retrieve-then-answer pipeline.** The model decides
  whether to search, with which query, and how many times, so small talk costs no search and a
  question that needs two facts from two documents gets two searches. On my 22-question set the
  agent answered **21 correctly, the fixed pipeline 19, at about twice the cost** per question
  ([docs/evaluation.md](docs/evaluation.md)). The price: more model calls (the history is re-sent
  every turn), more latency (a live question with two searches took 3.6 s), and a path that is not
  deterministic, bounded by a step limit of 4. The gap is 2 questions out of 22, one run, one model:
  evidence for a decision, not a benchmark.
- **Citations are verified in code, not trusted.** The output schema guarantees the shape of an
  answer, not that it is true. Every cited chunk must have been returned by a search in this run
  and every quote must appear verbatim in that chunk; otherwise the draft goes back to the model
  with the concrete problems, and if it still fails the answer is withheld (`unverified`). An
  invented citation is never shown. The same check yields character offsets, which the UI uses to
  highlight the passage. The price: a strict verbatim rule can reject a good paraphrase, and a retry
  costs a call.
- **One service: the API serves the built UI.** One domain, no CORS, one deploy, and the client IP
  the rate limiter sees is the real one. The price: UI and API ship and scale together, and the
  in-memory limit counters force a single process.
- Smaller choices. Postgres + pgvector instead of a separate vector database: one datastore, exact
  scans while the corpus is small. A shared access code and in-memory limits instead of accounts:
  enough protection for a demo. `claude-haiku-5-5` by default (about $0.0004 per question in the
  pipeline run; the model is a setting). A hand-written agent loop instead of a framework: the
  mechanics are visible and tested with a scripted model. Server-sent events over `fetch`:
  one-directional, plain HTTP.

## Known limitations

- **Citations are checked for existence, not for support.** The check proves that every cited chunk
  was provided and every quote is in it. It does not prove that each claim in the answer rests on
  those quotes: the model can add a true-sounding sentence that no citation covers. Read the
  answer as the model's words and the citations as the evidence it chose to show.
- **The rate-limit counters live in memory.** A restart, a redeploy or the free instance waking
  from sleep resets them, the daily cap included, so a spending limit in the Anthropic Console is
  mandatory, not optional.
- **Voyage's free tier is tight.** Without a payment method it allows 3 requests and 10,000
  tokens per minute; two visitors uploading at once can get a 503.
- **Cold start on a free instance.** It sleeps after inactivity. Emulated with 0.1 CPU and 512 MB,
  the image needed 110 s to be ready; the real wake-up time has not been measured.
- **Everyone with the code can delete any document.** There are no users.
- **The evaluation is small:** 22 questions written by me, 3 articles, one model. The citation
  check never rejected a draft in the pipeline run, so its retry path is covered by tests with a
  scripted model, not by field data.
- The text shown in the viewer is rebuilt from the stored chunks (the original is not kept), and
  sentence splitting is naive: an abbreviation like "e.g." ends a sentence.

## Run it locally

Prerequisites: Python 3.14, [uv](https://docs.astral.sh/uv/), Node 24, Docker.

    git clone https://github.com/kovrix/doc-qa-api.git && cd doc-qa-api
    uv sync
    cp .env.example .env        # local-only defaults (if 5432 is taken, change the port in both places)
    docker compose up -d        # Postgres 17 + pgvector on 127.0.0.1, wait for "healthy"
    uv run alembic upgrade head

Then either **without any key** (a scripted model and fake embeddings: the interface works, the
answers are not a measure of quality):

    uv run python scratch/demo_server.py --port 8001
    cd web && npm ci && API_PROXY_TARGET=http://127.0.0.1:8001 npm run dev    # http://localhost:5173

or **with the real services**: sign in to Anthropic (`ant auth login`, or
`export ANTHROPIC_API_KEY=...`), get a Voyage key and `export VOYAGE_API_KEY=...`, then

    uv run fastapi dev src/doc_qa_api/api.py                                   # API on :8000
    cd web && npm ci && npm run dev                                            # UI on :5173

Without `DOC_QA_ACCESS_CODE` the API is open in development. The Docker image, Neon and Render are
in [docs/deployment.md](docs/deployment.md).

## Tests

    uv run ruff check . && uv run pyright && uv run pytest      # backend
    cd web && npm run lint && npm test && npm run build         # frontend

470 backend tests with the database (386, with 84 skipped, without it) and 177 frontend tests. The
integration tests use the database from `docker compose`; each runs in a transaction that is rolled
back, against a real Postgres, with fake Anthropic and Voyage clients, so no test calls a paid API.
`scratch/` holds the manual scripts that do (they cost cents).

## Layout

    src/doc_qa_api/   chunking, embeddings, llm, repository, ingest, rag, agent, api, security
    web/              React + Vite + TypeScript UI, Vitest tests of the pure logic
    alembic/          migrations (pgvector extension, tables, HNSW index)
    docker/, Dockerfile   the production image and its start script
    scratch/          manual paid scripts, the evaluation, the demo server
    docs/             architecture, API, security, deployment, evaluation

More: [architecture](docs/architecture.md) · [HTTP API and event stream](docs/api.md) ·
[protection](docs/security.md) · [deployment](docs/deployment.md) ·
[evaluation](docs/evaluation.md)
