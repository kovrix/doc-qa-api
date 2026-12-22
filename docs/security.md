# Protection

Without it anyone who knows the address could spend the Anthropic and Voyage budget and delete
documents. Four layers, from the outside in.

1. **Who may call.** One shared access code, sent as `Authorization: Bearer <code>` to every
   endpoint except `GET /health`. It is compared with `secrets.compare_digest` by a middleware that
   runs before routing and before the request body is read, so a stranger gets 401 for everything,
   broken JSON and unknown paths included, never a 422 or 404 that would reveal the API's shape.
   In production `/docs`, `/redoc` and `/openapi.json` are not served at all.
   Generate a code: `python -c "import secrets; print(secrets.token_urlsafe(24))"`.
2. **How often.** Per client IP, sliding window, answered with `429` and a `Retry-After` header:
   `POST /ask` 10 per minute, `POST /documents` 5 per hour.
3. **How much in total.** A cap on `POST /ask` for the whole service per UTC day (default 200),
   because the code can travel further than intended. The reply is a `429` whose `Retry-After`
   runs to UTC midnight and whose body has `"code": "daily_limit"` (per-IP refusals say
   `"rate_limited"`).
4. **The last line.** A spending limit in the Anthropic Console and a dedicated, revocable API key
   for the deployment (`ANTHROPIC_API_KEY` in the platform's environment instead of `ant auth
   login`). Voyage's free tier has a hard request limit: two visitors at once can already get a
   503 on upload.

| Setting (env) | Default | Meaning |
|---|---|---|
| `DOC_QA_ENVIRONMENT` | `development` | `production` **refuses to start** without a strong access code |
| `DOC_QA_ACCESS_CODE` | unset | the code; in production at least 16 characters. Unset in development means no access control (a warning is logged) |
| `DOC_QA_CLIENT_IP_HEADER` | unset | header with the client IP behind a proxy, e.g. `cf-connecting-ip` |
| `DOC_QA_RATE_LIMIT_ASK` / `_WINDOW_SECONDS` | 10 / 60 | questions per IP per window |
| `DOC_QA_RATE_LIMIT_UPLOAD` / `_WINDOW_SECONDS` | 5 / 3600 | uploads per IP per window |
| `DOC_QA_DAILY_ASK_LIMIT` | 200 | questions per UTC day, all clients together |

## Things to know

- **The counters live in this process's memory.** A restart resets every limit and the daily cap,
  so a crash loop or a redeploy hands out fresh budgets, and several worker processes would each
  keep their own counters. Run one process, or move the counters to Redis (as `task-tracker-api`
  does) before scaling out. The limiter remembers at most 10,000 clients and forgets the oldest.
- **Behind a proxy every client looks like the proxy** unless `DOC_QA_CLIENT_IP_HEADER` is set. The
  header is ignored otherwise, because a client could invent any address and dodge the limits. Set
  it only when *every* request passes through a proxy that overwrites that header (Cloudflare does
  for `cf-connecting-ip`); a value that is not an IP address is ignored.
- **Everyone with the code can delete any document.** There are no users, so no isolation.
- **Uploads have no daily cap**, only the per-IP limit. That is enough for a demo as long as
  Anthropic and Voyage have spending limits on their side.
- **On a free Render instance the service sleeps, and waking it resets the counters**, the daily
  cap included. This makes the spending limit in the Anthropic Console mandatory.
- Requests refused with 401, 404 or 422 do not use up anyone's budget, and a request over its own
  per-IP limit does not eat the daily cap.
- The code is typed into the web UI and kept in `sessionStorage`; it is never built into the
  frontend bundle, where everyone could read it. Like any token in the browser, a script injected
  into the page could read it.
- The files of the web UI are public, because the page that asks for the code has to load without
  it: the public paths are exactly the files found in the build directory at startup. Every other
  path needs the code.
- Prompt injection: text from documents reaches the model only inside `<chunk>` tags in tool
  results, never in the system prompt, a closing tag inside a chunk is escaped, and the model
  cannot widen a search beyond the document the user selected.
