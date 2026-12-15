from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from doc_qa_api.config import Settings, get_settings


class Base(DeclarativeBase):
    pass


def make_engine(settings: Settings | None = None) -> AsyncEngine:
    """Create the async engine from DOC_QA_DATABASE_URL (one per process, dispose on shutdown)."""
    settings = settings or get_settings()
    if settings.database_url is None:
        raise RuntimeError("DOC_QA_DATABASE_URL is not set (see .env.example).")
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        echo=settings.db_echo,
    )
