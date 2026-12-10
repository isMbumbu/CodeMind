"""Pick the analyzer for a file. Languages without one get no facts (file-level analysis only)."""

from app.analysis.facts import FileFacts
from app.analysis.python_facts import python_facts
from app.analysis.ts_facts import ts_facts

ANALYZED_LANGUAGES = frozenset({"python", "typescript", "javascript"})


def extract_facts(path: str, language: str, content: str) -> FileFacts | None:
    if language == "python":
        return python_facts(path, content)
    if language in ("typescript", "javascript"):
        return ts_facts(path, content)
    return None
