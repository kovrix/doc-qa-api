import random

import pytest

from doc_qa_api.chunking import Chunk, split_text

PARAGRAPHS = (
    "Перший абзац говорить про річку. Вона довга й повноводна.\n\n"
    "Другий абзац про гори. Вони високі! Чи дійсно високі? Так, дуже.\n\n"
    "Третій абзац короткий."
)


def assert_invariants(text: str, chunks: list[Chunk], max_chars: int, overlap: int) -> None:
    covered = [False] * len(text)
    for n, chunk in enumerate(chunks):
        assert chunk.index == n
        assert text[chunk.start : chunk.end] == chunk.text
        assert 0 < len(chunk.text) <= max_chars
        for pos in range(chunk.start, chunk.end):
            covered[pos] = True
        if n:
            prev = chunks[n - 1]
            assert chunk.start > prev.start, "chunks must advance"
            assert chunk.end > prev.end, "each chunk must add new text"
            assert prev.end - chunk.start <= overlap, "overlap exceeds allowance"
            assert chunk.start <= prev.end, "gap between chunks"
    assert all(covered), "some characters are not in any chunk"


def test_empty_text_gives_no_chunks() -> None:
    assert split_text("", max_chars=10, overlap=2) == []


def test_text_shorter_than_limit_is_one_chunk() -> None:
    chunks = split_text("Hello world.", max_chars=100, overlap=10)
    assert chunks == [Chunk(0, "Hello world.", 0, 12)]


def test_text_exactly_at_limit_is_one_chunk() -> None:
    assert len(split_text("a" * 10, max_chars=10, overlap=3)) == 1


def test_whitespace_only_text_is_kept_not_lost() -> None:
    chunks = split_text("  \n ", max_chars=10, overlap=0)
    assert [c.text for c in chunks] == ["  \n "]


def test_prefers_paragraph_boundaries() -> None:
    chunks = split_text(PARAGRAPHS, max_chars=70, overlap=0)
    assert chunks[0].text.endswith("повноводна.\n\n")
    assert chunks[1].text.startswith("Другий абзац")
    assert_invariants(PARAGRAPHS, chunks, 70, 0)


def test_long_paragraph_splits_on_sentences() -> None:
    text = "Alpha one two. Beta three four. Gamma five six. Delta seven eight."
    chunks = split_text(text, max_chars=32, overlap=0)
    assert [c.text for c in chunks] == [
        "Alpha one two. Beta three four. ",
        "Gamma five six. ",
        "Delta seven eight.",
    ]
    assert_invariants(text, chunks, 32, 0)


def test_overlap_repeats_trailing_sentence() -> None:
    text = "One is here. Two is here. Three is here. Four is here."
    chunks = split_text(text, max_chars=30, overlap=13)
    assert chunks[0].text == "One is here. Two is here. "
    assert chunks[1].text == "Two is here. Three is here. "  # tail of chunk 0 is reused
    assert chunks[1].start < chunks[0].end
    assert_invariants(text, chunks, 30, 13)


def test_overlap_is_dropped_when_it_would_crowd_out_the_next_piece() -> None:
    text = "One is here. Two is here. Three is here. Four is here."
    chunks = split_text(text, max_chars=27, overlap=13)
    assert chunks[1].start == chunks[0].end  # "Two..." + "Three..." would be 28 > 27
    assert_invariants(text, chunks, 27, 13)


def test_no_overlap_when_piece_is_bigger_than_allowance() -> None:
    text = "First sentence is long enough. Second sentence is long enough."
    chunks = split_text(text, max_chars=31, overlap=5)
    assert chunks[1].start == chunks[0].end
    assert_invariants(text, chunks, 31, 5)


def test_overlap_never_blocks_progress_when_next_piece_is_large() -> None:
    # Reusing the tail would leave no room for the big next piece, so no overlap is used.
    text = "Short one. " + "x" * 30 + ". tail"
    chunks = split_text(text, max_chars=35, overlap=12)
    assert_invariants(text, chunks, 35, 12)


def test_long_sentence_is_cut_hard() -> None:
    text = "x" * 25
    chunks = split_text(text, max_chars=10, overlap=0)
    assert [len(c.text) for c in chunks] == [10, 10, 5]
    assert_invariants(text, chunks, 10, 0)


def test_hard_cut_with_overlap_has_no_char_level_overlap_but_covers_all() -> None:
    # Hard-cut pieces are max_chars wide, so none fits in a smaller overlap allowance.
    text = "y" * 25
    chunks = split_text(text, max_chars=10, overlap=4)
    assert "".join(c.text for c in chunks) == text
    assert_invariants(text, chunks, 10, 4)


def test_reconstruct_original_from_positions() -> None:
    chunks = split_text(PARAGRAPHS, max_chars=45, overlap=20)
    rebuilt = chunks[0].text
    for chunk in chunks[1:]:
        rebuilt += chunk.text[len(rebuilt) - chunk.start :]
    assert rebuilt == PARAGRAPHS


def test_handles_quotes_ellipsis_and_cyrillic() -> None:
    text = "Він сказав: «Привіт!» Потім пішов… Вона лишилась. «Чому?» — спитала вона."
    chunks = split_text(text, max_chars=30, overlap=10)
    assert_invariants(text, chunks, 30, 10)


def test_crlf_and_trailing_newlines_are_preserved() -> None:
    text = "Line one.\r\n\r\nLine two.\n\n\n"
    chunks = split_text(text, max_chars=12, overlap=0)
    assert "".join(c.text for c in chunks) == text
    assert_invariants(text, chunks, 12, 0)


def test_deterministic() -> None:
    assert split_text(PARAGRAPHS, max_chars=40, overlap=10) == split_text(
        PARAGRAPHS, max_chars=40, overlap=10
    )


@pytest.mark.parametrize(("max_chars", "overlap"), [(0, 0), (-1, 0), (10, -1), (10, 10), (10, 11)])
def test_invalid_parameters(max_chars: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        split_text("text", max_chars=max_chars, overlap=overlap)


def test_random_texts_keep_all_invariants() -> None:
    rng = random.Random(1234)
    alphabet = list("ab  .!?…\n«»\"'щї—") + [". ", "\n\n", "  "]
    for _ in range(500):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 200)))
        max_chars = rng.randint(1, 40)
        overlap = rng.randint(0, max_chars - 1)
        assert_invariants(
            text, split_text(text, max_chars=max_chars, overlap=overlap), max_chars, overlap
        )
