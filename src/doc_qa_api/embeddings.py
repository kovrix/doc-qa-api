"""Thin wrapper over the Voyage embeddings API, mirroring llm.py.

Texts are sent in batches of at most `Settings.embedding_batch_size`. Voyage SDK exceptions are
translated into the EmbeddingError hierarchy. The voyageai client defaults to max_retries=0,
so we enable retries when we build the client ourselves.
"""

from dataclasses import dataclass
from typing import Literal

import voyageai.error as voyage_error
from voyageai.client import Client

from doc_qa_api.config import Settings, get_settings

InputType = Literal["document", "query"]


class EmbeddingError(Exception):
    """Base class for all errors raised by this module."""


class EmbeddingAuthError(EmbeddingError):
    """Missing or invalid Voyage API key (set VOYAGE_API_KEY)."""


class EmbeddingRateLimitError(EmbeddingError):
    """Still rate limited after retries."""


class EmbeddingRequestError(EmbeddingError):
    """Voyage rejected the request (bad model, over-length text, too many tokens, ...)."""


class EmbeddingAPIError(EmbeddingError):
    """Server-side failure or any other API error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class EmbeddingConnectionError(EmbeddingError):
    """Network failure or timeout before a response arrived."""


class EmbeddingDimensionError(EmbeddingError):
    """The API returned vectors of an unexpected count or size (config/model mismatch)."""


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]  # same order as the input texts
    total_tokens: int


def _translate(exc: voyage_error.VoyageError) -> EmbeddingError:
    # Most specific first; all of these share the VoyageError base.
    message = str(exc)
    if isinstance(exc, voyage_error.AuthenticationError):
        return EmbeddingAuthError(message)
    if isinstance(exc, voyage_error.RateLimitError):
        return EmbeddingRateLimitError(message)
    if isinstance(exc, voyage_error.InvalidRequestError | voyage_error.MalformedRequestError):
        return EmbeddingRequestError(message)
    if isinstance(exc, voyage_error.APIConnectionError | voyage_error.Timeout):
        return EmbeddingConnectionError(message)
    return EmbeddingAPIError(message, getattr(exc, "http_status", None))


def embed_texts(
    texts: list[str],
    *,
    input_type: InputType,
    client: Client | None = None,
    settings: Settings | None = None,
) -> EmbeddingResult:
    """Embed `texts` in batches. Use input_type="document" for chunks, "query" for questions.

    Vectors come back in input order. Their count and size are checked against the settings, so
    a model/dimension mismatch fails here instead of later inside the database.
    """
    settings = settings or get_settings()
    if settings.embedding_batch_size < 1:
        raise ValueError("embedding_batch_size must be >= 1")
    if not texts:
        return EmbeddingResult([], 0)

    vectors: list[list[float]] = []
    total_tokens = 0
    try:
        client = client or Client(max_retries=settings.embedding_max_retries)
        for i in range(0, len(texts), settings.embedding_batch_size):
            batch = texts[i : i + settings.embedding_batch_size]
            response = client.embed(
                batch,
                model=settings.embedding_model,
                input_type=input_type,
                output_dimension=settings.embedding_dim,
            )
            batch_vectors = [[float(x) for x in vec] for vec in response.embeddings]
            _check_shape(batch_vectors, expected=len(batch), settings=settings)
            vectors.extend(batch_vectors)
            total_tokens += response.total_tokens
    except voyage_error.VoyageError as exc:
        raise _translate(exc) from exc
    return EmbeddingResult(vectors, total_tokens)


def _check_shape(vectors: list[list[float]], *, expected: int, settings: Settings) -> None:
    if len(vectors) != expected:
        raise EmbeddingDimensionError(f"Sent {expected} texts but received {len(vectors)} vectors.")
    for vec in vectors:
        if len(vec) != settings.embedding_dim:
            raise EmbeddingDimensionError(
                f"Model {settings.embedding_model!r} returned {len(vec)}-dim vectors, "
                f"expected DOC_QA_EMBEDDING_DIM={settings.embedding_dim}."
            )
