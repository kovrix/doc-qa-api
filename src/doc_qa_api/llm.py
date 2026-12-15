"""Thin wrapper over the Anthropic Messages API: one blocking call, one streaming call.

The SDK already retries retryable failures (max_retries=2), so there is no retry loop here.
Typed SDK exceptions are translated into our own LLMError hierarchy.
"""

from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, cast

import anthropic
from pydantic import BaseModel, ValidationError

from doc_qa_api.config import Settings, get_settings


class LLMError(Exception):
    """Base class for all errors raised by this module."""


class LLMAuthError(LLMError):
    """Missing or invalid credentials (401/403)."""


class LLMModelNotFoundError(LLMError):
    """Unknown model name (404). Check DOC_QA_LLM_MODEL."""


class LLMRateLimitError(LLMError):
    """Still rate limited after the SDK's own retries (429)."""


class LLMAPIError(LLMError):
    """Any other non-2xx response."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMConnectionError(LLMError):
    """Network failure before a response arrived (includes timeouts)."""


class LLMRefusalError(LLMError):
    """The model declined to answer (stop_reason == "refusal")."""

    def __init__(self, message: str, category: str | None = None) -> None:
        super().__init__(message)
        self.category = category


class LLMTruncatedError(LLMError):
    """The answer hit max_tokens, so the structured output is incomplete."""


class LLMInvalidOutputError(LLMError):
    """The model finished normally but its output does not match the schema."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class LLMResult:
    text: str
    usage: Usage
    stop_reason: str | None


def _translate(exc: anthropic.APIError) -> LLMError:
    # Most specific first. AuthenticationError/PermissionDeniedError/NotFoundError/
    # RateLimitError are all APIStatusError subclasses; APIConnectionError is a sibling.
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return LLMAuthError(exc.message)
    if isinstance(exc, anthropic.NotFoundError):
        return LLMModelNotFoundError(exc.message)
    if isinstance(exc, anthropic.RateLimitError):
        return LLMRateLimitError(exc.message)
    if isinstance(exc, anthropic.APIStatusError):
        return LLMAPIError(exc.message, exc.status_code)
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMConnectionError(exc.message)
    return LLMError(exc.message)


def _is_missing_credentials(exc: TypeError) -> bool:
    # The SDK raises a bare TypeError (not an APIError) when no credential can be resolved,
    # so we can only recognise it by message. This is SDK-version dependent: if the wording
    # changes, test_real_client_without_credentials_becomes_auth_error will fail.
    return "authentication method" in str(exc)


_NO_CREDENTIALS = "No credentials found: run `ant auth login` or export ANTHROPIC_API_KEY."


@contextmanager
def _translated_errors() -> Generator[None]:
    """Turn SDK exceptions into LLMError subclasses (one place for every entry point)."""
    try:
        yield
    except anthropic.APIError as exc:
        raise _translate(exc) from exc
    except anthropic.CredentialsError as exc:  # profile/federation credentials unusable
        raise LLMAuthError(str(exc)) from exc
    except TypeError as exc:
        if _is_missing_credentials(exc):
            raise LLMAuthError(_NO_CREDENTIALS) from exc
        raise


def _usage(message: anthropic.types.Message) -> Usage:
    return Usage(message.usage.input_tokens, message.usage.output_tokens)


def _text(message: anthropic.types.Message) -> str:
    # content is a list of blocks (text, thinking, tool_use, ...), not a string.
    return "".join(b.text for b in message.content if b.type == "text")


def complete(
    prompt: str,
    *,
    system: str | None = None,
    client: anthropic.Anthropic | None = None,
    settings: Settings | None = None,
) -> LLMResult:
    """One blocking request. Returns the text, token usage and stop reason."""
    settings = settings or get_settings()
    with _translated_errors():
        client = client or anthropic.Anthropic()  # may raise CredentialsError
        message = client.messages.create(
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            system=system or anthropic.omit,
            messages=[{"role": "user", "content": prompt}],
        )
    return LLMResult(_text(message), _usage(message), message.stop_reason)


def stream_text(
    prompt: str,
    *,
    system: str | None = None,
    client: anthropic.Anthropic | None = None,
    settings: Settings | None = None,
    on_done: Callable[[LLMResult], None] | None = None,
) -> Iterator[str]:
    """Yield text chunks as they arrive. `on_done` receives the final result (with usage)."""
    settings = settings or get_settings()
    with _translated_errors():
        client = client or anthropic.Anthropic()  # may raise CredentialsError
        with client.messages.stream(
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            system=system or anthropic.omit,
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            yield from stream.text_stream
            if on_done is not None:
                final = stream.get_final_message()
                on_done(LLMResult(_text(final), _usage(final), final.stop_reason))


def _raise_for_stop_reason(message: anthropic.types.Message, settings: Settings) -> None:
    if message.stop_reason == "refusal":
        details = message.stop_details
        raise LLMRefusalError(
            (details.explanation if details else None) or "The model refused to answer.",
            details.category if details else None,
        )
    if message.stop_reason == "max_tokens":
        raise LLMTruncatedError(
            f"Output cut off at max_tokens={settings.llm_max_tokens}; raise DOC_QA_LLM_MAX_TOKENS."
        )


def create_with_tools(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    system: str,
    client: anthropic.Anthropic | None = None,
    settings: Settings | None = None,
    on_usage: Callable[[Usage], None] | None = None,
) -> anthropic.types.Message:
    """One turn of a tool-use conversation: the raw Message, for the caller's loop to inspect.

    Same error translation, usage reporting and refusal/truncation checks as the other calls.
    `tool_choice` is left on auto (forced choice 400s on some models and, on Haiku 5.5, skips
    thinking). `messages` must stay append-only between turns: thinking blocks are only valid
    while everything sent before them is unchanged.
    """
    settings = settings or get_settings()
    with _translated_errors():
        client = client or anthropic.Anthropic()  # may raise CredentialsError
        message = client.messages.create(
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            system=system,
            tools=cast(Any, tools),
            messages=cast(Any, messages),
        )
    if on_usage is not None:
        on_usage(_usage(message))
    _raise_for_stop_reason(message, settings)
    return message


def complete_structured[T: BaseModel](
    prompt: str,
    schema: type[T],
    *,
    system: str | None = None,
    client: anthropic.Anthropic | None = None,
    settings: Settings | None = None,
    on_usage: Callable[[Usage], None] | None = None,
) -> T:
    """One request whose answer is validated against `schema`.

    `on_usage` receives the token usage as soon as the response arrives, before the stop reason
    is checked, so refused and truncated (still billed) requests are reported too.

    Not messages.parse(): parse() validates the JSON inside the SDK and raises a bare
    ValidationError on both truncated and refused output, hiding stop_reason. Here we send the
    same json_schema output format via create() and check stop_reason before validating, so
    refusals and truncation get their own errors.
    """
    settings = settings or get_settings()
    with _translated_errors():
        client = client or anthropic.Anthropic()  # may raise CredentialsError
        message = client.messages.create(
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            system=system or anthropic.omit,
            messages=[{"role": "user", "content": prompt}],
            output_config={
                "format": {"type": "json_schema", "schema": _json_schema(schema)},
            },
        )
    if on_usage is not None:
        on_usage(_usage(message))
    _raise_for_stop_reason(message, settings)
    try:
        return schema.model_validate_json(_text(message))
    except ValidationError as exc:
        raise LLMInvalidOutputError(f"Output does not match {schema.__name__}: {exc}") from exc


def _json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    return anthropic.transform_schema(schema)
