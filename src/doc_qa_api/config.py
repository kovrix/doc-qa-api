import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from doc_qa_api.dburl import to_asyncpg_url

log = logging.getLogger(__name__)


class Settings(BaseSettings):
    """App settings, read from env vars (prefix DOC_QA_) or .env.

    Credentials are intentionally absent: the Anthropic SDK resolves them itself
    (`ant auth login` profile or ANTHROPIC_API_KEY).
    """

    # hide_input_in_errors: a validation error must never print the offending value, which for
    # database_url is a URL with a password
    model_config = SettingsConfigDict(
        env_prefix="DOC_QA_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    llm_model: str = "claude-haiku-5-5"
    # Haiku 5.5 thinks by default and thinking tokens count towards max_tokens,
    # so keep generous headroom over the visible answer length.
    llm_max_tokens: int = 2048

    # Embeddings (Voyage). Credentials come from VOYAGE_API_KEY, read by the voyageai client.
    embedding_model: str = "voyage-4-lite"
    # Must match the model's output (and later the pgvector column). 1024 is the default for
    # the voyage-4 / voyage-3.5 families, which also allow 2048, 512 and 256.
    embedding_dim: int = 1024
    # Texts per request. Voyage allows up to 1000 texts and a per-model token cap.
    embedding_batch_size: int = 128
    embedding_max_retries: int = 2

    # Chunking (characters). Overlap is made of whole sentences, so it may come out smaller.
    chunk_max_chars: int = 1000
    chunk_overlap: int = 150

    # RAG: how many chunks go into the prompt. Measure on your own question set before changing.
    rag_top_k: int = 5
    # Agent loop: model calls allowed before giving up (each call re-sends the whole history).
    agent_max_steps: int = 4

    # SQLAlchemy async URL, e.g. postgresql+asyncpg://user:password@localhost:5432/doc_qa.
    # SecretStr keeps the password out of repr/logs; use .get_secret_value() to connect.
    database_url: SecretStr | None = None
    db_pool_size: int = 5
    db_echo: bool = False
    # pgvector hnsw.ef_search (1..1000, server default 40): candidates kept during an HNSW scan.
    # Higher = better recall, slower. search() sets it explicitly for every query.
    hnsw_ef_search: int = 40

    # HTTP API: largest request body accepted, in bytes (answered with 413 before parsing).
    # Cyrillic text takes 2+ bytes per character in UTF-8, so 500 kB is roughly 250k characters,
    # i.e. a few hundred chunks (and Voyage requests) per upload.
    max_request_bytes: int = 500_000

    # Directory with the built web UI (web/dist) to serve from this process, relative to where the
    # server is started. Unset: API only (in development Vite serves the UI). Set but not built:
    # the app refuses to start.
    frontend_dir: Path | None = None

    # --- Protection against strangers spending your money (see security.py) ---
    # "production" refuses to start without a strong access code instead of opening to everyone.
    environment: Literal["development", "production"] = "development"
    # One shared code, sent as `Authorization: Bearer <code>` to every endpoint except /health.
    # Unset in development means no access control at all. SecretStr keeps it out of repr/logs.
    access_code: SecretStr | None = None
    # Header that carries the client's IP behind a proxy (e.g. cf-connecting-ip). Ignored until
    # set: otherwise any client could pick its own address and dodge the limits. Set it only when
    # EVERY request passes through a proxy that overwrites this header.
    client_ip_header: str | None = None
    # Per client IP, sliding window. Counters live in this process's memory: a restart resets them
    # and several worker processes would each count on their own.
    rate_limit_ask: int = Field(default=10, ge=1)
    rate_limit_ask_window_seconds: int = Field(default=60, ge=1)
    rate_limit_upload: int = Field(default=5, ge=1)
    rate_limit_upload_window_seconds: int = Field(default=3600, ge=1)
    # Questions per UTC day for the whole service, however many IPs or codes are in play.
    daily_ask_limit: int = Field(default=200, ge=1)

    @field_validator("database_url", mode="before")
    @classmethod
    def _asyncpg_url(cls, value: object) -> object:
        """Accept the URL as a provider shows it (Neon: postgresql://...?sslmode=require&
        channel_binding=require) and turn it into the asyncpg form the driver needs, so that a
        pasted connection string cannot break a deploy. A URL already in that form is unchanged,
        and a blank value counts as unset."""
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not isinstance(raw, str):
            return value
        if not raw.strip():
            return None
        converted = to_asyncpg_url(raw)
        if converted != raw.strip():
            log.warning(
                "DOC_QA_DATABASE_URL was not in the asyncpg form (driver, sslmode or "
                "channel_binding): converted it. See scratch/check_database.py --convert."
            )
        return converted


@lru_cache
def get_settings() -> Settings:
    return Settings()
