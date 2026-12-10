"""Retrieval and graph metrics. Pure functions over labels and ranked results.

Definitions (k is the number of excerpts an answer receives):

- hit@k: the question has at least one relevant excerpt in the top k.
- recall@k: the share of a question's labelled locations that some top-k excerpt overlaps.
- MRR@k: 1 / rank of the first relevant excerpt (0 if none in the top k), averaged.
- random hit@k: the hit@k a random ranking would get in expectation, given how many of the
  snapshot's chunks overlap a labelled location. Small repositories have few chunks, so this
  baseline is what the other numbers should be read against.
- Graph precision and recall: over every target, the direct dependents the graph reports compared
  with the hand-labelled ones (micro-averaged).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import comb


@dataclass(frozen=True)
class Location:
    path: str
    start: int
    end: int

    def overlaps(self, path: str, start: int, end: int) -> bool:
        return self.path == path and self.start <= end and start <= self.end


@dataclass(frozen=True)
class Span:
    """A retrieved excerpt."""

    path: str
    start: int
    end: int


def relevant(span: Span, labels: Sequence[Location]) -> bool:
    return any(label.overlaps(span.path, span.start, span.end) for label in labels)


def hit(ranked: Sequence[Span], labels: Sequence[Location], k: int) -> float:
    return 1.0 if any(relevant(s, labels) for s in ranked[:k]) else 0.0


def recall(ranked: Sequence[Span], labels: Sequence[Location], k: int) -> float:
    if not labels:
        return 0.0
    found = sum(1 for label in labels if any(label.overlaps(s.path, s.start, s.end) for s in ranked[:k]))
    return found / len(labels)


def reciprocal_rank(ranked: Sequence[Span], labels: Sequence[Location], k: int) -> float:
    for rank, span in enumerate(ranked[:k], start=1):
        if relevant(span, labels):
            return 1.0 / rank
    return 0.0


def random_hit(total_chunks: int, relevant_chunks: int, k: int) -> float:
    """Expected hit@k of a uniformly random ranking: 1 - C(N - R, k) / C(N, k)."""
    if total_chunks <= 0 or relevant_chunks <= 0:
        return 0.0
    k = min(k, total_chunks)
    return 1.0 - comb(total_chunks - relevant_chunks, k) / comb(total_chunks, k)


@dataclass(frozen=True)
class SetScore:
    true_positives: int
    predicted: int
    expected: int

    @property
    def precision(self) -> float:
        return self.true_positives / self.predicted if self.predicted else 1.0

    @property
    def recall(self) -> float:
        return self.true_positives / self.expected if self.expected else 1.0


def set_score(predicted: set[str], expected: set[str]) -> SetScore:
    return SetScore(len(predicted & expected), len(predicted), len(expected))


def micro(scores: Sequence[SetScore]) -> SetScore:
    return SetScore(
        sum(s.true_positives for s in scores),
        sum(s.predicted for s in scores),
        sum(s.expected for s in scores),
    )
