from functools import lru_cache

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
