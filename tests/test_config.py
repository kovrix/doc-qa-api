from pathlib import Path

import pytest

from doc_qa_api.config import Settings


def test_database_url_is_read_from_env_and_hidden_in_repr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    url = "postgresql+asyncpg://u:s3cret@localhost:5432/db"
    monkeypatch.setenv("DOC_QA_DATABASE_URL", url)
    settings = Settings()
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url
    assert "s3cret" not in repr(settings)


def test_database_url_defaults_to_none(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.delenv("DOC_QA_DATABASE_URL", raising=False)
    assert Settings().database_url is None
