import pytest

from app.evaluation.calibrate import Scored, separable, sweep, top_scores


def row(kind, scores, relevant=None, id="q"):
    return Scored("r", kind, id, tuple(scores), tuple(relevant or [False] * len(scores)))


ROWS = [
    row("answerable", [0.7, 0.5], [False, True], "a1"),
    row("answerable", [0.6, 0.4], [True, False], "a2"),
    row("offtopic", [0.55, 0.3], id="o1"),
    row("unanswerable", [0.65], id="u1"),
]


def test_sweep_counts_relevant_chunks_and_questions_left():
    by_cut = {e["cutoff"]: e for e in sweep(ROWS, [0.45, 0.58, 0.7])}
    assert by_cut[0.45]["relevant_chunks_kept"] == 2
    assert by_cut[0.45]["offtopic_with_any_chunk"] == 1
    assert by_cut[0.58]["relevant_chunks_kept"] == 1  # 0.5 dropped, 0.6 kept
    assert by_cut[0.58]["answerable_with_relevant_chunk"] == 1
    assert by_cut[0.58]["answerable_with_any_chunk"] == 2
    assert by_cut[0.58]["offtopic_with_any_chunk"] == 0
    assert by_cut[0.7]["unanswerable_with_any_chunk"] == 0
    assert by_cut[0.7]["relevant_chunks"] == 2


def test_top_scores_by_kind():
    tops = top_scores(ROWS)
    assert tops["answerable"] == {"questions": 2, "min": 0.6, "median": pytest.approx(0.65), "max": 0.7}
    assert tops["offtopic"]["max"] == 0.55


def test_separable_only_when_every_offtopic_scores_below_every_answerable():
    assert separable(ROWS)
    assert not separable([*ROWS, row("offtopic", [0.62], id="o2")])
    assert not separable([r for r in ROWS if r.kind != "offtopic"])


def test_question_with_no_hits_has_no_chunk_left():
    [entry] = sweep([row("offtopic", [])], [0.1])
    assert entry["offtopic_with_any_chunk"] == 0
