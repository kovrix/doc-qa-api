# syntax=docker/dockerfile:1

# ---- Stage 1: build the web UI ------------------------------------------------------------------
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
# VITE_API_URL stays unset on purpose: the build calls the API on its own origin (/documents, /ask)
RUN npm run build

# ---- Stage 2: the API, serving the built UI -----------------------------------------------------
FROM python:3.14-slim

# uv, pinned to the version the lockfile was made with
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app

# Dependencies first, so editing the source does not reinstall them
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-editable --no-install-project
# The project itself (pyproject.toml asks for README.md when it is built)
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

COPY alembic.ini ./
COPY alembic ./alembic
COPY docker/start.sh ./start.sh
COPY --from=web /web/dist ./web/dist

# Production by default: without DOC_QA_ACCESS_CODE the container refuses to start, instead of
# opening the API (and your API budget) to everyone because a variable was forgotten.
# PORT is only a default, and it is Render's own default (10000): start.sh serves on whatever PORT
# says, so a platform that sets another one still works.
ENV DOC_QA_ENVIRONMENT=production \
    DOC_QA_FRONTEND_DIR=web/dist \
    PORT=10000

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER app

EXPOSE 10000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request as u; u.urlopen('http://127.0.0.1:%s/health' % os.environ['PORT'], timeout=3)"]

CMD ["sh", "start.sh"]
