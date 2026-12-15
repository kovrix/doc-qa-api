from types import SimpleNamespace
from typing import Any, cast

import pytest
import voyageai.error as verr
from voyageai.client import Client

from doc_qa_api import embeddings as emb
from doc_qa_api.config import Settings

SETTINGS = Settings(embedding_model="test-embed", embedding_dim=3, embedding_batch_size=2)


class FakeVoyage:
    """Returns [len(text), 0, 0] per text, so order and content are checkable."""

    def __init__(
        self, *, error: Exception | None = None, vector_dim: int = 3, drop_one: bool = False
    ) -> None:
        self.error, self.vector_dim, self.drop_one = error, vector_dim, drop_one
        self.calls: list[dict[str, Any]] = []

    def embed(self, texts: list[str], **kwargs: Any) -> Any:
        self.calls.append({"texts": texts, **kwargs})
        if self.error:
            raise self.error
        vectors = [[float(len(t))] + [0.0] * (self.vector_dim - 1) for t in texts]
        if self.drop_one:
            vectors = vectors[:-1]
        return SimpleNamespace(embeddings=vectors, total_tokens=len(texts) * 10)


def as_client(fake: FakeVoyage) -> Client:
    return cast(Client, fake)


def test_batches_are_capped_and_order_is_preserved() -> None:
    fake = FakeVoyage()
    texts = ["a", "bb", "ccc", "dddd", "eeeee"]
    result = emb.embed_texts(
        texts, input_type="document", client=as_client(fake), settings=SETTINGS
    )
    assert [len(c["texts"]) for c in fake.calls] == [2, 2, 1]
    assert [v[0] for v in result.vectors] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert result.total_tokens == 50


def test_passes_model_input_type_and_dimension() -> None:
    fake = FakeVoyage()
    emb.embed_texts(["q"], input_type="query", client=as_client(fake), settings=SETTINGS)
    call = fake.calls[0]
    assert call["model"] == "test-embed"
    assert call["input_type"] == "query"
    assert call["output_dimension"] == 3


def test_empty_input_makes_no_request() -> None:
    fake = FakeVoyage()
    result = emb.embed_texts([], input_type="document", client=as_client(fake), settings=SETTINGS)
    assert result == emb.EmbeddingResult([], 0)
    assert fake.calls == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (verr.AuthenticationError("bad key"), emb.EmbeddingAuthError),
        (verr.RateLimitError("slow down"), emb.EmbeddingRateLimitError),
        (verr.InvalidRequestError("too long"), emb.EmbeddingRequestError),
        (verr.MalformedRequestError("bad json"), emb.EmbeddingRequestError),
        (verr.APIConnectionError("no route"), emb.EmbeddingConnectionError),
        (verr.Timeout("timed out"), emb.EmbeddingConnectionError),
        (verr.ServiceUnavailableError("down"), emb.EmbeddingAPIError),
        (verr.ServerError("oops"), emb.EmbeddingAPIError),
    ],
)
def test_voyage_errors_are_translated(error: Exception, expected: type[emb.EmbeddingError]) -> None:
    fake = FakeVoyage(error=error)
    with pytest.raises(expected):
        emb.embed_texts(["x"], input_type="document", client=as_client(fake), settings=SETTINGS)


def test_api_error_keeps_http_status() -> None:
    fake = FakeVoyage(error=verr.ServerError("oops", http_status=503))
    with pytest.raises(emb.EmbeddingAPIError) as info:
        emb.embed_texts(["x"], input_type="document", client=as_client(fake), settings=SETTINGS)
    assert info.value.status_code == 503


def test_wrong_vector_dimension_is_detected() -> None:
    fake = FakeVoyage(vector_dim=5)
    with pytest.raises(emb.EmbeddingDimensionError, match="5-dim"):
        emb.embed_texts(["x"], input_type="document", client=as_client(fake), settings=SETTINGS)


def test_missing_vectors_are_detected() -> None:
    fake = FakeVoyage(drop_one=True)
    with pytest.raises(emb.EmbeddingDimensionError, match="Sent 2"):
        emb.embed_texts(
            ["a", "b"], input_type="document", client=as_client(fake), settings=SETTINGS
        )


def test_invalid_batch_size() -> None:
    with pytest.raises(ValueError):
        emb.embed_texts(
            ["x"],
            input_type="document",
            client=as_client(FakeVoyage()),
            settings=Settings(embedding_batch_size=0),
        )


def test_real_client_without_api_key_becomes_auth_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guards against SDK changes in the missing-key path. No network: fails before sending."""
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    with pytest.raises(emb.EmbeddingAuthError):
        emb.embed_texts(["x"], input_type="document", settings=SETTINGS)
