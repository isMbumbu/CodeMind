"""Walk a checkout and collect the source files worth indexing."""

import hashlib
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app.ingestion.languages import SKIP_DIRS, detect_language

# Minified or generated code: one very long line, or very long lines on average.
MAX_LINE_CHARS = 3_000
MAX_AVG_LINE_CHARS = 250


class IngestionLimitExceeded(Exception):
    """The repository exceeds a configured safety limit."""


@dataclass(frozen=True)
class SourceDocument:
    path: str  # POSIX path relative to the repository root
    language: str
    content: str
    sha256: str
    size_bytes: int
    line_count: int


@dataclass
class CollectionResult:
    documents: list[SourceDocument] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)


def _is_minified(content: str) -> bool:
    lines = content.splitlines()
    if not lines:
        return False
    longest = max(len(line) for line in lines)
    return longest > MAX_LINE_CHARS or sum(len(line) for line in lines) / len(lines) > MAX_AVG_LINE_CHARS


def collect_source_files(root: Path, *, max_file_bytes: int, max_files: int) -> CollectionResult:
    root = root.resolve()
    result = CollectionResult()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Prune ignored directories in place so os.walk never descends into them.
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            relative = path.relative_to(root).as_posix()
            # Never read through symlinks: a malicious repo could point one at /etc/passwd
            # or the worker's environment. The resolve() check is defence in depth.
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                result.skipped["symlink"] += 1
                continue
            language = detect_language(relative)
            if language is None:
                result.skipped["unsupported_type"] += 1
                continue
            size = path.stat().st_size
            if size > max_file_bytes:
                result.skipped["too_large"] += 1
                continue
            if size == 0:
                result.skipped["empty"] += 1
                continue
            raw = path.read_bytes()
            if b"\x00" in raw:
                result.skipped["binary"] += 1
                continue
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                result.skipped["not_utf8"] += 1
                continue
            if not content.strip():
                result.skipped["empty"] += 1
                continue
            if _is_minified(content):
                result.skipped["minified"] += 1
                continue
            if len(result.documents) >= max_files:
                raise IngestionLimitExceeded(f"The repository has more than {max_files} indexable files.")
            result.documents.append(
                SourceDocument(
                    path=relative,
                    language=language,
                    content=content,
                    sha256=hashlib.sha256(raw).hexdigest(),
                    size_bytes=size,
                    line_count=len(content.splitlines()),
                )
            )
    return result
