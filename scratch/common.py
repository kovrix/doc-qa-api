"""Shared helpers for the manual scripts in scratch/ (not part of the package)."""

import hashlib
import json
import math
import random
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from doc_qa_api.config import Settings, get_settings
from doc_qa_api.embeddings import EmbeddingRateLimitError, EmbeddingResult, InputType, embed_texts
from doc_qa_api.evaluation import CorpusDoc
from doc_qa_api.ingest import Embedder, ingest_document
from doc_qa_api.llm import Usage
from doc_qa_api.schemas import Answer, Citation

CACHE_PATH = Path(__file__).parent / ".cache" / "embeddings.json"


def fake_vector(t: str) -> list[float]:
    """Deterministic pseudo-embedding for --dry-run (meaningless similarity)."""
    rng = random.Random(hashlib.sha256(t.encode()).digest())
    v = [rng.gauss(0, 1) for _ in range(get_settings().embedding_dim)]
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


class Pacer:
    """Voyage without a payment method allows 3 requests/min and 10K tokens/min.

    Sends texts in small batches, at least `pause` seconds apart, and retries once a minute
    after a 429. With pause=0 and a big batch it is just embed_texts.
    """

    def __init__(self, pause: float, batch: int) -> None:
        self.pause, self.batch = pause, batch
        self.last = 0.0
        self.tokens = 0
        self.requests = 0

    def embed(
        self, texts: list[str], input_type: InputType, batch: int | None = None
    ) -> EmbeddingResult:
        size = batch or self.batch
        vectors: list[list[float]] = []
        for i in range(0, len(texts), size):
            result = self._request(texts[i : i + size], input_type)
            vectors.extend(result.vectors)
        return EmbeddingResult(vectors, 0)

    def _request(self, part: list[str], input_type: InputType) -> EmbeddingResult:
        for attempt in range(4):
            wait = self.last + self.pause - time.monotonic()
            if wait > 0:
                print(f"  ...pausing {wait:.0f}s (rate limit)", flush=True)
                time.sleep(wait)
            try:
                result = embed_texts(part, input_type=input_type)
            except EmbeddingRateLimitError:
                self.last = time.monotonic()
                if attempt == 3:
                    raise
                print("  ...rate limited, waiting 61s and retrying", flush=True)
                time.sleep(61)
                continue
            self.last = time.monotonic()
            self.tokens += result.total_tokens
            self.requests += 1
            return result
        raise AssertionError("unreachable")


class CachedEmbedder:
    """Disk cache in front of Pacer, keyed by (model, dim, input_type, text).

    Re-running an experiment with other k or ranking code costs nothing; changing the chunking
    only embeds the chunks that are new. Delete scratch/.cache/ to start over.
    """

    def __init__(self, pacer: Pacer, path: Path | None = CACHE_PATH) -> None:
        s = get_settings()
        self.pacer, self.path = pacer, path
        self.prefix = f"{s.embedding_model}|{s.embedding_dim}"
        self.store: dict[str, list[float]] = {}
        self.hits = 0
        self.misses = 0
        if path is not None and path.exists():
            self.store = json.loads(path.read_text())

    def _key(self, text: str, input_type: InputType) -> str:
        return hashlib.sha256(f"{self.prefix}|{input_type}|{text}".encode()).hexdigest()

    def embed(
        self, texts: list[str], input_type: InputType, batch: int | None = None
    ) -> EmbeddingResult:
        missing = list(
            dict.fromkeys(t for t in texts if self._key(t, input_type) not in self.store)
        )
        self.hits += len(texts) - len(missing)
        self.misses += len(missing)
        if missing:
            result = self.pacer.embed(missing, input_type, batch)
            for text, vector in zip(missing, result.vectors, strict=True):
                self.store[self._key(text, input_type)] = vector
            self._save()
        return EmbeddingResult([self.store[self._key(t, input_type)] for t in texts], 0)

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.store))
        tmp.replace(self.path)


@dataclass(frozen=True)
class LoadedCorpus:
    stems: dict[int, str]  # document id -> stem
    chunks: dict[str, list[tuple[int, str, int]]]  # stem -> (chunk index, text, chunk id)

    @property
    def n_chunks(self) -> int:
        return sum(len(v) for v in self.chunks.values())

    def texts(self, stem: str) -> list[tuple[int, str]]:
        return [(index, text) for index, text, _ in self.chunks[stem]]


async def load_corpus(
    session: AsyncSession,
    corpus: Sequence[CorpusDoc],
    docs_dir: Path,
    embed: Embedder,
    settings: Settings,
) -> LoadedCorpus:
    """Ingest every corpus document (first `max_chars` characters) and describe the chunks."""
    stems: dict[int, str] = {}
    chunks: dict[str, list[tuple[int, str, int]]] = {}
    for item in corpus:
        text = (docs_dir / f"{item.stem}.txt").read_text(encoding="utf-8")[: item.max_chars]
        doc = await ingest_document(session, item.stem, text, embed=embed, settings=settings)
        stems[doc.id] = item.stem
        chunks[item.stem] = [(c.index, c.text, c.id) for c in doc.chunks]
        print(f"ingested {item.stem:<15} {len(text):>6} chars -> {len(doc.chunks):>3} chunks")
    return LoadedCorpus(stems, chunks)


# $ per 1M tokens (input, output). Source: Anthropic price list for these model ids.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


@dataclass(frozen=True)
class Negative:
    id: str
    lang: str
    text: str
    absent: str  # regex that must NOT match the corpus: proves the answer is really absent


NEGATIVES = [
    Negative("neg-1", "en", "Who painted the Mona Lisa?", r"Mona|Leonardo|Мона|Леонардо"),
    Negative(
        "neg-2",
        "uk",
        "Яка максимальна швидкість руху поїздів Київського метро?",
        r"км/год|швидкість руху|максимальна швидк",
    ),
    Negative(
        "neg-3",
        "en",
        "What is the population of the city of Kherson?",
        r"inhabitants|residents|population of",
    ),
]


def cost(model: str, usages: list[Usage]) -> float | None:
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    tin = sum(u.input_tokens for u in usages)
    tout = sum(u.output_tokens for u in usages)
    return (tin * price_in + tout * price_out) / 1e6


def snip(text: str, width: int) -> str:
    one = " ".join(text.split())
    return one if len(one) <= width else one[: width - 1] + "…"


def fake_complete(prompt: str, system: str) -> Answer:
    """--dry-run stand-in for Claude: quotes the start of the first chunk it is given."""
    if any(n.text in prompt for n in NEGATIVES):
        return Answer(answer="The documents do not contain this.", citations=[], found=False)
    match = re.search(r'<chunk id="(\d+)">\n(.*?)\n</chunk>', prompt, re.S)
    assert match
    quote = " ".join(match.group(2).split())[:40]
    return Answer(
        answer="(fake answer)",
        found=True,
        citations=[Citation(chunk_id=int(match[1]), quote=quote)],
    )
