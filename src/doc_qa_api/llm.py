"""Thin wrapper over the Anthropic Messages API: one blocking call, one streaming call.

The SDK already retries retryable failures (max_retries=2), so there is no retry loop here.
Typed SDK exceptions are translated into our own LLMError hierarchy.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import anthropic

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
    try:
        client = client or anthropic.Anthropic()  # may raise CredentialsError
        message = client.messages.create(
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            system=system or anthropic.omit,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIError as exc:
        raise _translate(exc) from exc
    except anthropic.CredentialsError as exc:  # profile/federation credentials unusable
        raise LLMAuthError(str(exc)) from exc
    except TypeError as exc:
        if _is_missing_credentials(exc):
            raise LLMAuthError(_NO_CREDENTIALS) from exc
        raise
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
    try:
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
    except anthropic.APIError as exc:
        raise _translate(exc) from exc
    except anthropic.CredentialsError as exc:  # profile/federation credentials unusable
        raise LLMAuthError(str(exc)) from exc
    except TypeError as exc:
        if _is_missing_credentials(exc):
            raise LLMAuthError(_NO_CREDENTIALS) from exc
        raise
