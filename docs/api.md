# HTTP API

Run it locally with `uv run fastapi dev src/doc_qa_api/api.py` (http://127.0.0.1:8000; interactive
docs at `/docs` in development, not served in production). One engine and one Anthropic client are
created at startup and closed on shutdown. Every endpoint except `GET /health` needs the access
code, see [security.md](security.md).

| Request | Result |
|---|---|
| `GET /health` | `{"status": "ok"}`; touches nothing, needs no code |
| `POST /documents` `{"title", "text"}` | 201 with `{id, title, created_at, chunks}`; 422 on a blank title or text, 413 above `DOC_QA_MAX_REQUEST_BYTES` (default 500000), 502/503 if the embedding provider fails (nothing is stored) |
| `GET /documents` | the documents, newest first, with chunk counts |
| `GET /documents/{id}` | `{id, title, created_at, chunks, text}`; 404 if unknown |
| `DELETE /documents/{id}` | 204 (its chunks go with it); 404 if unknown |
| `POST /ask` `{"question", "document_id"?}` | `text/event-stream`; 422 on an empty question and 404 on an unknown `document_id`, both before the stream starts |

`GET /documents/{id}` rebuilds the text from the stored chunks (the original is not kept). Citation
offsets are exact; stretches of whitespace only that ingestion dropped come back as spaces.

## The event stream of `POST /ask`

The last event is always `done`. Try it:

    curl -N localhost:8000/ask -H 'content-type: application/json' -d '{"question": "..."}'

| Event | Data |
|---|---|
| `step` | `{step, max_steps}`: the model is being called |
| `search` | `{step, query, document_id, hits: [{chunk_id, document_id, score}]}`: what the model received |
| `rejected` | `{step, problems}`: a draft answer failed citation verification (the agent may retry) |
| `answer` | `{status, found, answer, citations, steps, searches}`; `status` is one of `answered`, `not_found`, `unverified`, `step_limit`; `answer` is empty unless answered or not found |
| `error` | `{code, message}`: a model failure ended the run. The HTTP status is already 200 by then; details stay in the server log |
| `done` | `{}` |

Refusals that can be decided before any work (401, 404, 413, 422, 429) are real HTTP statuses: the
checks run before the stream starts, otherwise a 200 with an error event would hide them.

## Citations

Each citation is `{document_id, document_title, chunk_id, quote, start, end}`. `start` and `end`
are a half-open character span in the text **as it was uploaded**, so `text[start:end] == quote`
and a UI can highlight it.

A character is a Unicode code point (a Python `str` index): an emoji counts as one. A JavaScript
client must not use `String.slice`, which counts UTF-16 units, and should split with `Array.from`
(the web UI does). If a quote only matched after Unicode normalisation it has no exact offset: the
span is then the whole chunk and `quote` is the model's wording.

## Behaviour worth knowing

- Closing the connection cancels the agent run; a model call already in flight still finishes.
- When there is nothing to search (no chunks at all, or none in the requested document) the stream
  is just `answer` (`not_found`, `steps: 0`) and `done`: the model is not called.
- No database connection is held while the model thinks: the session is committed after the
  lookup and after every search.
