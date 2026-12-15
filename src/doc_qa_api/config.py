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


@lru_cache
def get_settings() -> Settings:
    return Settings()
