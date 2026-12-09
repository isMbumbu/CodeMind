"""Line-window chunking bounded by both line count and token count.

This is the language-agnostic baseline. Symbol-aware chunking (functions, classes) builds on
top of it and falls back to it for unsupported languages.
"""

from dataclasses import dataclass

from app.ingestion.tokens import Tokenizer


@dataclass(frozen=True)
class TextChunk:
    start_line: int  # 1-indexed, inclusive
    end_line: int  # 1-indexed, inclusive
    text: str
    token_count: int


def window_chunks(
    content: str, *, max_lines: int, overlap: int, max_tokens: int, tokenizer: Tokenizer
) -> list[TextChunk]:
    if max_lines < 1:
        raise ValueError("max_lines must be at least 1")
    if not 0 <= overlap < max_lines:
        raise ValueError("overlap must be >= 0 and smaller than max_lines")
    lines = content.splitlines()
    # +1 approximates the newline joining each line to the next.
    line_tokens = [n + 1 for n in tokenizer.count_many(lines)] if lines else []
    chunks: list[TextChunk] = []
    start = 0
    while start < len(lines):
        end, tokens = start, 0
        # Always take at least one line, even if that line alone exceeds the budget.
        while (
            end < len(lines)
            and end - start < max_lines
            and (end == start or tokens + line_tokens[end] <= max_tokens)
        ):
            tokens += line_tokens[end]
            end += 1
        text = "\n".join(lines[start:end])
        if tokens > max_tokens:
            # A single oversized line: keep the line reference, truncate what gets embedded.
            text = tokenizer.truncate(text, max_tokens)
        if text.strip():
            chunks.append(TextChunk(start + 1, end, text, tokenizer.count(text)))
        if end >= len(lines):
            break
        start = max(start + 1, end - overlap)
    return chunks
