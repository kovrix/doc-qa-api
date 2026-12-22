import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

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


# --- the database URL as a provider shows it -----------------------------------------------------

NEON = (
    "postgresql://neondb_owner:s3cretPass@ep-cool-sun-123456.eu-central-1.aws.neon.tech/doc_qa"
    "?sslmode=require&channel_binding=require"
)
CONVERTED = (
    "postgresql+asyncpg://neondb_owner:s3cretPass@ep-cool-sun-123456.eu-central-1.aws.neon.tech/"
    "doc_qa?ssl=require"
)


@pytest.fixture
def no_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # a developer's own .env must not leak into these tests


def test_a_raw_neon_string_in_the_environment_works_as_is(
    monkeypatch: pytest.MonkeyPatch, no_dotenv: None
) -> None:
    # What went wrong on the first deploy: sslmode/channel_binding reached asyncpg and crashed it
    monkeypatch.setenv("DOC_QA_DATABASE_URL", NEON)
    settings = Settings()
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == CONVERTED
    assert "s3cretPass" not in repr(settings)


def test_a_url_in_the_asyncpg_form_is_left_exactly_as_it_is(no_dotenv: None) -> None:
    settings = Settings(database_url=CONVERTED)  # pyright: ignore[reportArgumentType]
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == CONVERTED


@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_a_blank_url_counts_as_unset(
    monkeypatch: pytest.MonkeyPatch, no_dotenv: None, blank: str
) -> None:
    monkeypatch.setenv("DOC_QA_DATABASE_URL", blank)
    assert Settings().database_url is None


def test_converting_is_logged_without_the_secret(
    monkeypatch: pytest.MonkeyPatch, no_dotenv: None, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("DOC_QA_DATABASE_URL", NEON)
    with caplog.at_level(logging.WARNING, logger="doc_qa_api.config"):
        Settings()
    assert "converted it" in caplog.text
    assert "s3cretPass" not in caplog.text and "neon.tech" not in caplog.text


def test_a_url_that_needs_no_conversion_logs_nothing(
    monkeypatch: pytest.MonkeyPatch, no_dotenv: None, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("DOC_QA_DATABASE_URL", CONVERTED)
    with caplog.at_level(logging.WARNING, logger="doc_qa_api.config"):
        Settings()
    assert caplog.text == ""


@pytest.mark.parametrize("bad", ["not a url", "mysql://user:topsecretpw@host/db"])
def test_a_url_that_is_not_postgres_fails_without_printing_the_password(
    monkeypatch: pytest.MonkeyPatch, no_dotenv: None, bad: str
) -> None:
    monkeypatch.setenv("DOC_QA_DATABASE_URL", bad)
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert "topsecretpw" not in str(caught.value)
    assert "DOC_QA_DATABASE_URL" in str(caught.value) or "database_url" in str(caught.value)
