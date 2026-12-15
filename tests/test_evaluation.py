import pytest

from doc_qa_api.evaluation import (
    EvalSet,
    chance_hit_rate,
    compute_metrics,
    first_rank,
    normalize,
    relevant_chunks,
)


def test_normalize_collapses_whitespace_and_newlines() -> None:
    assert normalize("a  b\n\n c\t d ") == "a b c d"


def test_relevant_chunks_matches_across_line_wraps_and_multiple_gold() -> None:
    chunks = [(0, "intro text"), (1, "the term was\nintroduced in a  2020 paper"), (2, "other")]
    assert relevant_chunks(chunks, ["introduced in a 2020 paper"]) == {1}
    assert relevant_chunks(chunks, ["no such text", "intro text"]) == {0}
    assert relevant_chunks(chunks, ["missing"]) == set()


def test_relevant_chunks_in_overlap_region_returns_both_chunks() -> None:
    chunks = [(0, "start overlap phrase"), (1, "overlap phrase end")]
    assert relevant_chunks(chunks, ["overlap phrase"]) == {0, 1}


def test_first_rank_is_one_based_and_none_when_absent() -> None:
    assert first_rank(["a", "b", "c"], {"b", "c"}) == 2
    assert first_rank(["a", "b"], {"z"}) is None
    assert first_rank([], {"z"}) is None
    assert first_rank([("d", 1), ("d", 2)], {("d", 2)}) == 2


def test_compute_metrics_hit_rates_and_mrr() -> None:
    m = compute_metrics([1, 3, None, 5, 8], ks=[1, 3, 5, 8])
    assert m.n == 5
    assert m.hit_at == {1: 0.2, 3: 0.4, 5: 0.6, 8: 0.8}
    assert m.mrr == pytest.approx((1 + 1 / 3 + 0 + 1 / 5 + 1 / 8) / 5)


def test_hit_rate_is_monotonic_in_k() -> None:
    m = compute_metrics([2, 7, None, 1], ks=[1, 2, 3, 5, 8])
    values = [m.hit_at[k] for k in (1, 2, 3, 5, 8)]
    assert values == sorted(values)


def test_compute_metrics_rejects_empty() -> None:
    with pytest.raises(ValueError):
        compute_metrics([], ks=[1])


def test_chance_hit_rate() -> None:
    assert chance_hit_rate(10, 1, 3) == pytest.approx(0.3)
    assert chance_hit_rate(10, 2, 1) == pytest.approx(0.2)
    assert chance_hit_rate(10, 9, 5) == 1.0  # fewer irrelevant chunks than k
    assert chance_hit_rate(4, 1, 8) == 1.0  # k larger than the corpus
    with pytest.raises(ValueError):
        chance_hit_rate(10, 0, 3)


def test_eval_set_schema_requires_gold_and_valid_language() -> None:
    ok = {
        "corpus": [{"stem": "a_en"}],
        "questions": [{"id": "q1", "lang": "en", "text": "?", "doc": "a_en", "gold": ["x"]}],
    }
    assert EvalSet.model_validate(ok).questions[0].gold == ["x"]
    bad = {
        "corpus": [],
        "questions": [{"id": "q1", "lang": "fr", "text": "?", "doc": "a_en", "gold": ["x"]}],
    }
    with pytest.raises(ValueError):
        EvalSet.model_validate(bad)
    with pytest.raises(ValueError):
        EvalSet.model_validate(
            {
                "corpus": [],
                "questions": [{"id": "q1", "lang": "en", "text": "?", "doc": "a_en", "gold": []}],
            }
        )
