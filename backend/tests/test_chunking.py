import pytest

from app.ingestion.chunking import window_chunks
from app.ingestion.tokens import get_tokenizer

TOKENIZER = get_tokenizer("text-embedding-3-small")


def numbered(n: int) -> str:
    return "\n".join(f"line {i}" for i in range(1, n + 1))


def chunk(content: str, **kwargs: int) -> list[tuple[int, int]]:
    params = {"max_lines": 100, "overlap": 15, "max_tokens": 1200, **kwargs}
    return [(c.start_line, c.end_line) for c in window_chunks(content, tokenizer=TOKENIZER, **params)]


def test_line_numbers_are_one_indexed_and_text_matches() -> None:
    content = numbered(250)
    chunks = window_chunks(content, max_lines=100, overlap=15, max_tokens=1200, tokenizer=TOKENIZER)
    lines = content.splitlines()
    for c in chunks:
        assert c.text == "\n".join(lines[c.start_line - 1 : c.end_line])
    assert chunks[0].start_line == 1
    assert chunks[-1].end_line == 250


def test_zero_overlap_means_no_overlap() -> None:
    # Regression: the original chunker treated overlap=0 as "use the default (15)".
    assert chunk(numbered(250), overlap=0) == [(1, 100), (101, 200), (201, 250)]


def test_overlap_is_applied() -> None:
    assert chunk(numbered(250), overlap=15) == [(1, 100), (86, 185), (171, 250)]


def test_every_line_is_covered() -> None:
    content = numbered(1_003)
    covered: set[int] = set()
    for start, end in chunk(content, max_lines=37, overlap=5):
        covered.update(range(start, end + 1))
    assert covered == set(range(1, 1_004))


def test_token_budget_is_respected() -> None:
    content = "\n".join("word " * 40 for _ in range(200))  # ~40 tokens per line
    chunks = window_chunks(content, max_lines=100, overlap=0, max_tokens=300, tokenizer=TOKENIZER)
    assert len(chunks) > 2
    assert all(c.token_count <= 300 for c in chunks)


def test_single_oversized_line_is_truncated_not_dropped() -> None:
    content = "short\n" + "x = " + "a + " * 5_000 + "\nafter"
    chunks = window_chunks(content, max_lines=100, overlap=0, max_tokens=200, tokenizer=TOKENIZER)
    big = next(c for c in chunks if c.start_line == 2)
    assert big.end_line == 2
    assert big.token_count <= 200
    assert chunks[-1].text == "after"


def test_blank_windows_are_skipped_and_empty_content_yields_nothing() -> None:
    assert chunk("") == []
    assert chunk("\n\n\n") == []


@pytest.mark.parametrize(("max_lines", "overlap"), [(10, 10), (10, 20), (10, -1), (0, 0)])
def test_invalid_window_parameters_are_rejected(max_lines: int, overlap: int) -> None:
    # Regression: overlap >= size used to produce one chunk per line.
    with pytest.raises(ValueError):
        chunk(numbered(50), max_lines=max_lines, overlap=overlap)
