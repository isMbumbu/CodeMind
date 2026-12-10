"""Scoring answers, deterministically, so a run can be repeated and audited.

- A citation is *grounded* when the lines it cites overlap an excerpt the model was actually sent.
  An ungrounded citation points at code the model never saw: invented, or misremembered.
- A citation *hits the answer* when it overlaps a labelled location (where the dataset says the
  answer is). Other code can be relevant too, so a miss is not always wrong; the rate is a lower
  bound on citation accuracy.
- A citation is *line-accurate* when code the sentence names in backticks (`derive_key`,
  `self.salt`) appears in the cited lines of the file at that commit. Overlapping an excerpt is
  not enough: a model citing [signer.py:151-155] for code at lines 200-213 cites the right file
  and the wrong lines. Citations whose sentence names no code cannot be checked this way and are
  counted separately.
- An answer *admits missing evidence* when it says plainly that the code shown does not contain
  what was asked. This is detected with fixed phrases (ADMISSION_PATTERNS), not by a model; the raw
  answers are kept with every run so the detection can be checked by reading them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import median

from app.answering.service import NO_EVIDENCE_ANSWER
from app.evaluation.metrics import Location, Span


@dataclass(frozen=True)
class Cited:
    path: str
    start: int
    end: int

    def overlaps(self, path: str, start: int, end: int) -> bool:
        return self.path == path and self.start <= end and start <= self.end


_BRACKET = re.compile(r"\[([^\[\]\n]{3,400})\]")
# A path has an extension or a folder, so list indexes ([0]) and words ([note]) are not citations.
_PATH = r"[^\s`:,;\[\]]+\.[A-Za-z0-9]+|[^\s`:,;\[\]]+/[^\s`:,;\[\]]+"
_ONE = re.compile(rf"^\s*`?({_PATH}):L?(\d+)(?:\s*-\s*L?(\d+))?`?\s*$")


def parse_citations(text: str) -> list[Cited]:
    """Every [path:start-end] or [path:line] in the answer, including several in one bracket
    separated by commas or semicolons. Markdown links ([text](url)) are not citations."""
    found: list[Cited] = []
    for match in _BRACKET.finditer(text):
        if text[match.end() : match.end() + 1] == "(":
            continue  # a Markdown link
        for part in re.split(r"[;,]", match.group(1)):
            one = _ONE.match(part)
            if one:
                start = int(one.group(2))
                end = int(one.group(3) or start)
                found.append(Cited(one.group(1), min(start, end), max(start, end)))
    return found


ADMISSION_PATTERNS = [
    # The fixed reply when nothing relevant was retrieved.
    re.escape(NO_EVIDENCE_ANSWER[:40]),
    # "the excerpts do not contain / show / mention ...", "the provided code doesn't include ..."
    r"\b(?:excerpts?|snippets?|provided (?:code|files?|context)|code (?:shown|provided)"
    r"|repository|codebase)\b"
    r"[^.\n]{0,80}?\b(?:do(?:es)?\s*n[o']t|never)\b[^.\n]{0,40}?"
    r"\b(?:contain|show|include|mention|reference|implement|define|provide|describe|appear|cover)",
    # "not shown / found / present in the excerpts / code / repository"
    r"\bnot (?:shown|present|found|included|mentioned|implemented|visible|covered|defined|available)\b"
    r"[^.\n]{0,40}?\b(?:excerpts?|code|repository|codebase|provided)",
    r"\bno (?:evidence|mention|reference|indication|implementation|code)\b[^.\n]{0,60}?"
    r"\b(?:excerpts?|code|repository|codebase|provided|shown)",
    r"\b(?:cannot|can't|unable to|could not|couldn't|did not|didn't)\s+"
    r"(?:determine|verify|confirm|find|answer)\b",
]
_ADMISSION = [re.compile(p, re.IGNORECASE) for p in ADMISSION_PATTERNS]


def admits_missing_evidence(text: str) -> bool:
    """Says the code shown does not contain what was asked. A "## Not shown in the excerpts"
    heading alone does not count: good answers use it for their limits."""
    body = re.sub(r"^#+\s*Not shown in the excerpts\s*$", "", text, flags=re.IGNORECASE | re.MULTILINE)
    return any(p.search(body) for p in _ADMISSION)


_TICKED = re.compile(r"`([^`\n]{2,80})`")
_SEGMENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z`*])|\n+")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def _names(segment: str) -> set[str]:
    """Code names a sentence mentions in backticks: identifiers, and the parts of dotted names."""
    names: set[str] = set()
    for ticked in _TICKED.findall(segment):
        names.update(_IDENTIFIER.findall(ticked))
    return names


def line_accuracy(text: str, files: Mapping[str, Sequence[str]]) -> tuple[int, int, list[str]]:
    """(checkable citations, line-accurate ones, the inaccurate ones as path:start-end).

    A citation is checkable when its sentence names code in backticks and its file is known;
    accurate when one of those names appears within the cited lines."""
    checkable = accurate = 0
    wrong: list[str] = []
    for segment in _SEGMENT.split(text):
        names = _names(segment)
        if not names:
            continue
        for c in parse_citations(segment):
            lines = files.get(c.path)
            if lines is None:
                continue
            checkable += 1
            cited = "\n".join(lines[c.start - 1 : c.end])
            if any(re.search(rf"\b{re.escape(n)}\b", cited) for n in names):
                accurate += 1
            else:
                wrong.append(f"{c.path}:{c.start}-{c.end}")
    return checkable, accurate, wrong


@dataclass(frozen=True)
class AnswerScore:
    citations: int
    grounded: int
    hits_label: bool | None  # None for questions without labels
    label_citations: int
    context_had_label: bool | None
    admits_missing: bool
    ungrounded: list[str]
    # Line accuracy (None when the files were not given).
    checkable: int | None = None
    line_accurate: int | None = None
    inaccurate: list[str] | None = None
    # How many lines citations span: wide citations are easy to get "right" and hard to use.
    median_cited_lines: float | None = None


def score_answer(
    text: str,
    sent: Sequence[Span],
    labels: Iterable[Location] = (),
    files: Mapping[str, Sequence[str]] | None = None,
) -> AnswerScore:
    labels = list(labels)
    cited = parse_citations(text)
    grounded = [c for c in cited if any(c.overlaps(s.path, s.start, s.end) for s in sent)]
    on_label = [c for c in cited if any(c.overlaps(lab.path, lab.start, lab.end) for lab in labels)]
    widths = sorted(c.end - c.start + 1 for c in cited)
    checkable, accurate, wrong = line_accuracy(text, files) if files is not None else (None, None, None)
    return AnswerScore(
        citations=len(cited),
        grounded=len(grounded),
        hits_label=bool(on_label) if labels else None,
        label_citations=len(on_label),
        context_had_label=any(lab.overlaps(s.path, s.start, s.end) for lab in labels for s in sent)
        if labels
        else None,
        admits_missing=admits_missing_evidence(text),
        ungrounded=[f"{c.path}:{c.start}-{c.end}" for c in cited if c not in grounded],
        checkable=checkable,
        line_accurate=accurate,
        inaccurate=wrong,
        median_cited_lines=float(median(widths)) if widths else None,
    )
