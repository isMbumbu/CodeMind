"""Evaluation metrics and the labelled datasets' shape."""

from pathlib import Path

import pytest

from app.evaluation.metrics import Location, Span, hit, micro, random_hit, recall, reciprocal_rank, set_score
from app.evaluation.run import Dataset

DATASETS = sorted((Path(__file__).parents[1] / "app" / "evaluation" / "datasets").glob("*.json"))
LABELS = [Location("a.py", 10, 20), Location("b.py", 1, 5)]


def test_hit_recall_and_reciprocal_rank() -> None:
    ranked = [Span("c.py", 1, 50), Span("a.py", 15, 40), Span("b.py", 6, 9)]
    assert hit(ranked, LABELS, k=1) == 0.0 and hit(ranked, LABELS, k=2) == 1.0
    assert recall(ranked, LABELS, k=3) == 0.5  # b.py:6-9 does not overlap b.py:1-5
    assert reciprocal_rank(ranked, LABELS, k=3) == 0.5
    assert reciprocal_rank(ranked, LABELS, k=1) == 0.0


def test_random_baseline() -> None:
    assert random_hit(10, 1, 1) == pytest.approx(0.1)
    assert random_hit(10, 2, 9) == 1.0  # only 8 chunks are irrelevant, so 9 picks must include one
    assert random_hit(0, 0, 8) == 0.0


def test_graph_scores_are_micro_averaged() -> None:
    a = set_score({"x", "y"}, {"x"})
    b = set_score(set(), {"z"})
    total = micro([a, b])
    assert (a.precision, a.recall) == (0.5, 1.0)
    assert (total.precision, total.recall) == (0.5, 0.5)


@pytest.mark.parametrize("path", DATASETS, ids=lambda p: p.stem)
def test_datasets_are_well_formed(path: Path) -> None:
    dataset = Dataset.model_validate_json(path.read_text())
    ids = [q.id for q in dataset.retrieval] + [g.id for g in dataset.graph]
    assert len(ids) == len(set(ids))
    assert len(dataset.commit) == 40
    assert all(loc.start <= loc.end for q in dataset.retrieval for loc in q.relevant)
    assert all(g.target.startswith("sym:") and g.dependents for g in dataset.graph)
