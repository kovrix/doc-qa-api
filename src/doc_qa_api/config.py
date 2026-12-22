from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings, read from env vars (prefix DOC_QA_) or .env.

    Credentials are intentionally absent: the Anthropic SDK resolves them itself
    (`ant auth login` profile or ANTHROPIC_API_KEY).
    """

    model_config = SettingsConfigDict(env_prefix="DOC_QA_", env_file=".env", extra="ignore")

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
