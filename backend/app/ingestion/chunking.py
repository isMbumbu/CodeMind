"""Chunking bounded by both line count and token count.

- window_chunks: fixed windows of lines with overlap. The language-agnostic baseline, used for
  files the analyser does not parse.
- symbol_chunks: chunks that follow definitions. A function or class that fits the budget is never
  cut; small neighbours are merged into one chunk; a class too large is split between its methods;
  only a single definition too large for the budget falls back to windows inside its own lines.
  An excerpt then shows a whole function with its signature, instead of the tail of one and the
  head of the next.
"""

from collections import defaultdict
from collections.abc import Sequence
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


@dataclass(frozen=True)
class Definition:
    """Where a function, class or method is, from static analysis (1-indexed, inclusive)."""

    qualname: str
    start_line: int
    end_line: int
    parent: str | None = None


def symbol_chunks(
    content: str,
    definitions: Sequence[Definition],
    *,
    max_lines: int,
    overlap: int,
    max_tokens: int,
    tokenizer: Tokenizer,
) -> list[TextChunk]:
    lines = content.splitlines()
    if not lines:
        return []
    line_tokens = [n + 1 for n in tokenizer.count_many(lines)]
    prefix = [0]
    for n in line_tokens:
        prefix.append(prefix[-1] + n)

    known = {d.qualname for d in definitions}
    children: dict[str | None, list[Definition]] = defaultdict(list)
    for d in definitions:
        start, end = max(1, d.start_line), min(len(lines), d.end_line)
        if start <= end:
            parent = d.parent if d.parent in known else None
            children[parent].append(Definition(d.qualname, start, end, parent))

    def fits(start: int, end: int) -> bool:
        return end - start + 1 <= max_lines and prefix[end] - prefix[start - 1] <= max_tokens

    def chunk(start: int, end: int) -> list[TextChunk]:
        text = "\n".join(lines[start - 1 : end])
        return [TextChunk(start, end, text, tokenizer.count(text))] if text.strip() else []

    def windows(start: int, end: int) -> list[TextChunk]:
        pieces = window_chunks(
            "\n".join(lines[start - 1 : end]),
            max_lines=max_lines,
            overlap=min(overlap, max_lines - 1),
            max_tokens=max_tokens,
            tokenizer=tokenizer,
        )
        return [
            TextChunk(p.start_line + start - 1, p.end_line + start - 1, p.text, p.token_count) for p in pieces
        ]

    def split(start: int, end: int, defs: list[Definition]) -> list[TextChunk]:
        """Chunks covering lines start..end, cutting only between the given definitions."""
        units: list[tuple[int, int, Definition | None]] = []
        cursor = start
        for d in sorted(defs, key=lambda d: (d.start_line, -d.end_line)):
            if d.start_line < cursor or d.end_line > end:
                continue  # overlaps one already placed (e.g. a nested arrow function listed twice)
            if d.start_line > cursor:
                units.append((cursor, d.start_line - 1, None))
            units.append((d.start_line, d.end_line, d))
            cursor = d.end_line + 1
        if cursor <= end:
            units.append((cursor, end, None))

        out: list[TextChunk] = []
        pending: tuple[int, int] | None = None
        for unit_start, unit_end, owner in units:
            if fits(unit_start, unit_end):
                if pending and fits(pending[0], unit_end):
                    pending = (pending[0], unit_end)
                else:
                    if pending:
                        out += chunk(*pending)
                    pending = (unit_start, unit_end)
                continue
            if pending:
                out += chunk(*pending)
                pending = None
            inner = children.get(owner.qualname, []) if owner else []
            out += split(unit_start, unit_end, inner) if inner else windows(unit_start, unit_end)
        if pending:
            out += chunk(*pending)
        return out

    return split(1, len(lines), children[None])
