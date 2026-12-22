"""Split text into overlapping chunks, preferring paragraph, then sentence boundaries.

Pure and dependency-free. Every chunk satisfies ``text[chunk.start:chunk.end] == chunk.text``
and the chunks together cover every character of the input.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

# A paragraph break is a blank line; trailing whitespace stays with the paragraph before it.
_PARAGRAPH_BREAK = re.compile(r"\n[^\S\n]*\n\s*")
# Sentence end: terminal punctuation, optional closing quotes/brackets, then whitespace.
# Naive on purpose: abbreviations such as "e.g. " or "т. д. " will be split too.
_SENTENCE_BREAK = re.compile(r"[.!?…]+[\"'»”’)\]]*\s+")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    start: int  # offset of the first character in the original text
    end: int  # offset one past the last character (exclusive)


def split_text(text: str, *, max_chars: int, overlap: int) -> list[Chunk]:
    """Split `text` into chunks of at most `max_chars` characters.

    Boundaries are chosen at paragraph breaks first, then sentence ends; a sentence longer
    than `max_chars` is cut hard every `max_chars` characters. Consecutive chunks share a tail
    of at most `overlap` characters, made of whole pieces, so the overlap can be smaller than
    `overlap` (down to zero) when the neighbouring piece is bigger than the allowance.

    Whitespace is preserved (it stays at the end of the piece before it), so a whitespace-only
    text yields one chunk; callers that don't want those can filter on ``chunk.text.strip()``.
    Empty text yields no chunks.
    """
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    if not 0 <= overlap < max_chars:
        raise ValueError("overlap must satisfy 0 <= overlap < max_chars")
    if not text:
        return []

    pieces = _pieces(text, max_chars)
    chunks: list[Chunk] = []
    i = 0
    while True:
        start = pieces[i][0]
        j = i  # exclusive end of the pieces packed into this chunk
        while j < len(pieces) and pieces[j][1] - start <= max_chars:
            j += 1
        end = pieces[j - 1][1]  # j > i: every piece is <= max_chars
        chunks.append(Chunk(len(chunks), text[start:end], start, end))
        if j == len(pieces):
            return chunks

        # Next chunk starts k <= j: reuse trailing pieces as overlap, but only while the
        # next piece (j) still fits after them, so every chunk adds new text and we progress.
        k = j
        while (
            k > i + 1
            and end - pieces[k - 1][0] <= overlap
            and pieces[j][1] - pieces[k - 1][0] <= max_chars
        ):
            k -= 1
        i = k


def _pieces(text: str, max_chars: int) -> list[tuple[int, int]]:
    """Contiguous (start, end) spans covering `text`, each at most `max_chars` long."""
    spans: list[tuple[int, int]] = []
    for p_start, p_end in _split_by(_PARAGRAPH_BREAK, text, 0, len(text)):
        if p_end - p_start <= max_chars:
            spans.append((p_start, p_end))
            continue
        for s_start, s_end in _split_by(_SENTENCE_BREAK, text, p_start, p_end):
            for pos in range(s_start, s_end, max_chars):
                spans.append((pos, min(pos + max_chars, s_end)))
    return spans


def _split_by(pattern: re.Pattern[str], text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Cut text[start:end] after each match of `pattern`, keeping the match with its left side."""
    spans: list[tuple[int, int]] = []
    pos = start
    for match in pattern.finditer(text, start, end):
        if match.end() > pos:
            spans.append((pos, match.end()))
            pos = match.end()
    if pos < end:
        spans.append((pos, end))
    return spans


def join_chunks(chunks: Iterable[Chunk]) -> str:
    """Rebuild the text the chunks were cut from, so that ``text[c.start:c.end] == c.text``.

    The database keeps chunks, not the original. They cover the text completely (see
    split_text) except for whitespace-only chunks, which ingestion drops: those stretches have
    no stored characters, so they come back as spaces of the same length. Offsets therefore
    stay exact; only the kind of whitespace inside such a gap, and trailing whitespace after
    the last chunk, can differ from what was uploaded.
    """
    ordered = sorted(chunks, key=lambda c: c.start)
    out = [" "] * max((c.end for c in ordered), default=0)
    for c in ordered:
        if len(c.text) != c.end - c.start:
            raise ValueError(
                f"chunk {c.index} spans {c.end - c.start} characters but holds {len(c.text)}"
            )
        out[c.start : c.end] = c.text  # a str is iterated character by character
    return "".join(out)
