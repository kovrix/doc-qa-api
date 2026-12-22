#!/bin/sh
# Container entrypoint: check the settings, migrate the database, serve.
# One process on purpose: the rate-limit counters live in memory, so no --workers.
set -eu

# 1. Refuse to start with unsafe settings BEFORE touching the database
#    (production without a strong DOC_QA_ACCESS_CODE, or a frontend directory that was not built).
python - <<'PY'
import sys

from doc_qa_api.config import get_settings
from doc_qa_api.frontend import resolve_frontend_dir
from doc_qa_api.security import ConfigurationError, check_serving_config

try:
    settings = get_settings()
    check_serving_config(settings)
    resolve_frontend_dir(settings)
except ConfigurationError as exc:
    sys.exit(f"error: {exc}")
PY

# 2. Migrate, retrying: a serverless database (Neon) may still be waking up on the first attempt
attempts="${MIGRATION_ATTEMPTS:-5}"
pause="${MIGRATION_RETRY_SECONDS:-5}"
n=1
until alembic upgrade head; do
    if [ "$n" -ge "$attempts" ]; then
        echo "error: migrations failed after $n attempts" >&2
        exit 1
    fi
    echo "migration attempt $n failed; retrying in ${pause}s" >&2
    n=$((n + 1))
    sleep "$pause"
done

# 3. Serve on the port the platform gives us. exec: uvicorn becomes PID 1 and gets the signals.
exec uvicorn doc_qa_api.api:app --host 0.0.0.0 --port "${PORT:-8000}"
