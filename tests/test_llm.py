from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import anthropic
import httpx2 as httpx
import pytest
from anthropic.types import Message, TextBlock, ThinkingBlock, Usage

from doc_qa_api import llm
from doc_qa_api.config import Settings

SETTINGS = Settings(llm_model="test-model", llm_max_tokens=123)


def make_message(text: str = "hello", stop_reason: str = "end_turn") -> Message:
    return Message.model_construct(
        id="msg_1",
        type="message",
        role="assistant",
        model="test-model",
        content=[
            ThinkingBlock(type="thinking", thinking="", signature="sig"),
            TextBlock(type="text", text=text, citations=None),
        ],
        stop_reason=stop_reason,
        stop_sequence=None,
        usage=Usage.model_construct(input_tokens=10, output_tokens=5),
    )


def status_error(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("boom", response=httpx.Response(status, request=request), body=None)


class FakeStream:
    def __init__(self, chunks: list[str], message: Message, fail_after: int | None = None):
        self._chunks, self._message, self._fail_after = chunks, message, fail_after

    @property
    def text_stream(self) -> Iterator[str]:
        for i, chunk in enumerate(self._chunks):
            if self._fail_after == i:
                raise anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))
            yield chunk

    def get_final_message(self) -> Message:
        return self._message


class FakeMessages:
    def __init__(
        self,
        *,
        result: Message | None = None,
        error: Exception | None = None,
        stream: FakeStream | None = None,
    ):
        self.result, self.error, self.stream_obj = result, error, stream
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Message:
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result

    @contextmanager
    def stream(self, **kwargs: Any) -> Generator[FakeStream]:
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        assert self.stream_obj is not None
        yield self.stream_obj


class FakeClient:
    def __init__(self, messages: FakeMessages):
        self.messages = messages


def as_client(messages: FakeMessages) -> anthropic.Anthropic:
    return cast(anthropic.Anthropic, FakeClient(messages))


def test_complete_returns_text_usage_and_uses_settings() -> None:
    fake = FakeMessages(result=make_message("hi there"))
    result = llm.complete("q", system="sys", client=as_client(fake), settings=SETTINGS)
    assert result.text == "hi there"  # thinking block skipped
    assert result.usage == llm.Usage(10, 5)
    assert result.stop_reason == "end_turn"
    assert fake.calls == [
        {
            "model": "test-model",
            "max_tokens": 123,
            "messages": [{"role": "user", "content": "q"}],
            "system": "sys",
        }
    ]


@pytest.mark.parametrize(
    ("cls", "status", "expected"),
    [
        (anthropic.AuthenticationError, 401, llm.LLMAuthError),
        (anthropic.PermissionDeniedError, 403, llm.LLMAuthError),
        (anthropic.NotFoundError, 404, llm.LLMModelNotFoundError),
        (anthropic.RateLimitError, 429, llm.LLMRateLimitError),
        (anthropic.InternalServerError, 500, llm.LLMAPIError),
        (anthropic.BadRequestError, 400, llm.LLMAPIError),
    ],
)
def test_complete_translates_status_errors(
    cls: type[anthropic.APIStatusError], status: int, expected: type[llm.LLMError]
) -> None:
    fake = FakeMessages(error=status_error(cls, status))
    with pytest.raises(expected) as info:
        llm.complete("q", client=as_client(fake), settings=SETTINGS)
    if expected is llm.LLMAPIError:
        assert isinstance(info.value, llm.LLMAPIError)
        assert info.value.status_code == status


def test_complete_translates_connection_error() -> None:
    err = anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))
    with pytest.raises(llm.LLMConnectionError):
        llm.complete("q", client=as_client(FakeMessages(error=err)), settings=SETTINGS)


def test_stream_yields_chunks_and_reports_usage() -> None:
    fake = FakeMessages(stream=FakeStream(["a", "b", "c"], make_message("abc")))
    done: list[llm.LLMResult] = []
    chunks = list(
        llm.stream_text("q", client=as_client(fake), settings=SETTINGS, on_done=done.append)
    )
    assert chunks == ["a", "b", "c"]
    assert done[0].text == "abc"
    assert done[0].usage == llm.Usage(10, 5)


def test_stream_translates_error_on_open() -> None:
    fake = FakeMessages(error=status_error(anthropic.RateLimitError, 429))
    with pytest.raises(llm.LLMRateLimitError):
        list(llm.stream_text("q", client=as_client(fake), settings=SETTINGS))


def test_stream_translates_error_mid_stream() -> None:
    fake = FakeMessages(stream=FakeStream(["a", "b"], make_message(), fail_after=1))
    got: list[str] = []
    with pytest.raises(llm.LLMConnectionError):
        for chunk in llm.stream_text("q", client=as_client(fake), settings=SETTINGS):
            got.append(chunk)
    assert got == ["a"]


def _no_credentials() -> TypeError:
    return TypeError(
        "Could not resolve authentication method. Expected one of api_key ... to be set."
    )


def test_complete_missing_credentials_becomes_auth_error() -> None:
    fake = FakeMessages(error=_no_credentials())
    with pytest.raises(llm.LLMAuthError):
        llm.complete("q", client=as_client(fake), settings=SETTINGS)


def test_stream_missing_credentials_becomes_auth_error() -> None:
    fake = FakeMessages(error=_no_credentials())
    with pytest.raises(llm.LLMAuthError):
        list(llm.stream_text("q", client=as_client(fake), settings=SETTINGS))


def test_unrelated_type_error_is_not_swallowed() -> None:
    fake = FakeMessages(error=TypeError("something else"))
    with pytest.raises(TypeError, match="something else"):
        llm.complete("q", client=as_client(fake), settings=SETTINGS)


def test_real_client_without_credentials_becomes_auth_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Guards the message match against SDK wording changes. No network: fails before sending."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(llm.LLMAuthError):
        llm.complete("q", settings=SETTINGS)
    with pytest.raises(llm.LLMAuthError):
        list(llm.stream_text("q", settings=SETTINGS))


def test_real_client_with_missing_profile_becomes_auth_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """ANTHROPIC_CONFIG_DIR pointing at an empty dir makes the SDK raise CredentialsError."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
    with pytest.raises(llm.LLMAuthError):
        llm.complete("q", settings=SETTINGS)
    with pytest.raises(llm.LLMAuthError):
        list(llm.stream_text("q", settings=SETTINGS))
