"""Unified-diff hunks to changed line numbers."""

import re
from dataclasses import dataclass

HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass(frozen=True)
class LineChanges:
    removed: frozenset[int]  # base lines deleted or replaced (1-indexed)
    added: frozenset[int]  # head lines added or replacing others (1-indexed)


def parse_patch(patch: str) -> LineChanges:
    """Changed lines of one file's patch, as GitHub returns it (hunks without file headers)."""
    removed: set[int] = set()
    added: set[int] = set()
    old = new = 0
    in_hunk = False
    for line in patch.splitlines():
        header = HUNK_HEADER.match(line)
        if header:
            old, new = int(header[1]), int(header[2])
            in_hunk = True
            continue
        if not in_hunk or line.startswith("\\"):  # "\ No newline at end of file"
            continue
        if line.startswith("-"):
            removed.add(old)
            old += 1
        elif line.startswith("+"):
            added.add(new)
            new += 1
        else:
            old += 1
            new += 1
    return LineChanges(frozenset(removed), frozenset(added))
