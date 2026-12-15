"""Pure helpers for chunk-level retrieval evaluation (no I/O, no database, no network).

A question is labelled with gold substrings: text that appears in the document and contains
the answer. A chunk is relevant if its text contains any gold substring. We then ask where the
first relevant chunk lands in the ranked results.
"""

import math
from collections.abc import Container, Hashable, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field


class CorpusDoc(BaseModel):
    stem: str  # file name without extension, e.g. "rag_en"; the suffix is the language
    max_chars: int | None = None  # use only the first max_chars characters


class Question(BaseModel):
    id: str
    lang: Literal["uk", "en"]
    text: str
    doc: str  # stem of the document that holds the answer
    gold: list[str] = Field(min_length=1)  # any one of these substrings marks a relevant chunk


class EvalSet(BaseModel):
    corpus: list[CorpusDoc]
    questions: list[Question]


def normalize(text: str) -> str:
    """Collapse all whitespace runs (including newlines) so wrapping does not break matches."""
    return " ".join(text.split())


def relevant_chunks(chunks: Sequence[tuple[int, str]], gold: Sequence[str]) -> set[int]:
    """Indices of the (index, text) chunks whose text contains any gold substring."""
    needles = [normalize(g) for g in gold]
    return {index for index, text in chunks if any(n in normalize(text) for n in needles)}


def first_rank(ranked: Sequence[Hashable], relevant: Container[Hashable]) -> int | None:
    """1-based position of the first relevant item in `ranked`, or None if absent."""
    for position, item in enumerate(ranked, start=1):
        if item in relevant:
            return position
    return None


@dataclass(frozen=True)
class Metrics:
    n: int
    hit_at: dict[int, float]  # k -> share of questions with a relevant chunk in the top k
    mrr: float  # mean reciprocal rank (0 for questions with no relevant chunk in the results)


def compute_metrics(ranks: Sequence[int | None], ks: Sequence[int]) -> Metrics:
    """`ranks` holds the first-relevant rank per question (None = not retrieved)."""
    if not ranks:
        raise ValueError("no questions to score")
    n = len(ranks)
    hit_at = {k: sum(1 for r in ranks if r is not None and r <= k) / n for k in ks}
    mrr = sum(1 / r for r in ranks if r is not None) / n
    return Metrics(n, hit_at, mrr)


def chance_hit_rate(n_chunks: int, n_relevant: int, k: int) -> float:
    """P(at least one relevant chunk in k chunks drawn at random): the do-nothing baseline."""
    if n_relevant < 1 or n_chunks < 1:
        raise ValueError("need at least one chunk and one relevant chunk")
    k = min(k, n_chunks)
    if n_chunks - n_relevant < k:
        return 1.0
    return 1 - math.comb(n_chunks - n_relevant, k) / math.comb(n_chunks, k)
