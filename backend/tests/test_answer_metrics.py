"""The answer evaluation's scoring rules: citations, grounding, and admitting missing evidence."""

from app.answering.service import NO_EVIDENCE_ANSWER
from app.evaluation.answer_metrics import Cited, admits_missing_evidence, parse_citations, score_answer
from app.evaluation.metrics import Location, Span


def test_parses_every_citation_form_the_answers_use() -> None:
    text = (
        "Keys are derived in `derive_key` [src/itsdangerous/signer.py:182-213]. "
        "Compared in constant time [src/itsdangerous/signer.py:24]; see also "
        "[src/a.py:1-3, src/b.ts:10-12; README.md:L4-L6]. A [link](https://example.com) is not one, "
        "nor is a list index [0] or [note]."
    )
    assert parse_citations(text) == [
        Cited("src/itsdangerous/signer.py", 182, 213),
        Cited("src/itsdangerous/signer.py", 24, 24),
        Cited("src/a.py", 1, 3),
        Cited("src/b.ts", 10, 12),
        Cited("README.md", 4, 6),
    ]


def test_a_citation_is_grounded_only_if_the_model_was_sent_those_lines() -> None:
    sent = [Span("src/signer.py", 170, 220)]
    score = score_answer("Real [src/signer.py:182-190]. Invented [src/other.py:1-5].", sent)
    assert (score.citations, score.grounded) == (2, 1)
    assert score.ungrounded == ["src/other.py:1-5"]


def test_hitting_the_labelled_answer_and_whether_the_context_had_it() -> None:
    labels = [Location("src/signer.py", 182, 213)]
    hit = score_answer("[src/signer.py:200-205]", [Span("src/signer.py", 170, 220)], labels)
    assert hit.hits_label is True and hit.context_had_label is True and hit.label_citations == 1
    # The answer location was retrieved but the model cited something else: an answering miss.
    miss = score_answer("[src/signer.py:10-20]", [Span("src/signer.py", 1, 220)], labels)
    assert miss.hits_label is False and miss.context_had_label is True
    # Not retrieved at all: a retrieval miss.
    lost = score_answer("[src/x.py:1-2]", [Span("src/x.py", 1, 9)], labels)
    assert lost.context_had_label is False
    # Questions without labels (unanswerable ones) have no label score.
    assert score_answer("no", []).hits_label is None


def test_admitting_missing_evidence_is_detected_from_plain_statements() -> None:
    for text in [
        NO_EVIDENCE_ANSWER,
        "The excerpts do not contain any Redis usage.",
        "The provided code doesn't show how tokens are revoked.",
        "Nothing about S3 is shown; uploads are not implemented in the repository excerpts.",
        "There is no evidence of encryption in the code shown.",
        "I cannot determine which RSA key is used from these excerpts.",
    ]:
        assert admits_missing_evidence(text), text


def test_a_normal_answer_with_a_limits_section_does_not_count_as_admitting() -> None:
    text = (
        "## Findings\n- Keys are derived with HMAC [src/signer.py:182-213].\n"
        "## Not shown in the excerpts\nHow callers choose the salt.\n"
    )
    assert not admits_missing_evidence(text)
    assert not admits_missing_evidence("The signer does not use the system clock [src/signer.py:3-4].")


def _record(rid: str, answerable: bool, **score: object) -> dict[str, object]:
    base: dict[str, object] = {"citations": 1, "grounded": 1, "hits_label": None, "label_citations": 0}
    base |= {"context_had_label": None, "admits_missing": False, "ungrounded": []}
    return {
        "id": rid,
        "answerable": answerable,
        "repository": "a/b",
        "chat_model": "m",
        "score": base | score,
    }


RECORDS = [
    _record("a1", True, hits_label=True, label_citations=1, context_had_label=True),
    _record("a2", True, hits_label=False, context_had_label=True, admits_missing=True),
    _record(
        "a3", True, hits_label=False, context_had_label=False, admits_missing=True, citations=0, grounded=0
    ),
    _record("u1", False, admits_missing=True, citations=0, grounded=0),
    _record("u2", False, citations=2, grounded=1, ungrounded=["x.py:1-2"]),
]


def test_summary_separates_retrieval_misses_from_answering_misses() -> None:
    from app.evaluation.answers import summarize

    summary = summarize(RECORDS)
    assert summary["citations"]["grounded_rate"] == round(3 / 4, 3)
    assert summary["answerable"]["cites_answer_location"] == round(1 / 3, 3)
    assert summary["answerable"]["cites_answer_location_when_retrieved"] == 0.5
    assert summary["answerable"]["flagged_missing_when_retrieved"] == ["a2"]
    assert summary["answerable"]["flagged_missing_not_retrieved"] == ["a3"]
    assert summary["unanswerable"] == {
        "questions": 2,
        "admits_missing_evidence": 0.5,
        "ids_not_admitted": ["u2"],
    }
    # Unanswerable and flagged answers still need reading.
    assert summary["verdicts"]["unread"] == ["u1", "u2", "a2", "a3"]


def test_read_verdicts_decide_declines() -> None:
    from app.evaluation.answers import summarize

    read = {
        "u1": {"verdict": "declined", "evidence": "The excerpts do not contain Redis."},
        "u2": {"verdict": "asserted_absent_feature", "evidence": "Tokens are cached in Redis."},
        "a2": {"verdict": "answered", "evidence": "A caveat in an otherwise complete answer."},
        "a3": {"verdict": "declined", "evidence": "Cannot determine: the code was not retrieved."},
    }
    verdicts = summarize(RECORDS, read)["verdicts"]
    assert verdicts["unread"] == []
    assert verdicts["unanswerable_declined"] == 0.5
    assert verdicts["unanswerable_asserted_absent_feature"] == ["u2"]
    # a3 declined, but its answer was never retrieved: honest, not a wrong "I don't know".
    assert verdicts["wrong_declines"] == []


SIGNER = ["" for _ in range(220)]
SIGNER[181] = "    def derive_key(self, secret_key=None):"
SIGNER[199] = '        if self.key_derivation == "concat":'
SIGNER[154] = "        self.salt = salt"


def test_line_accuracy_checks_named_code_is_in_the_cited_lines() -> None:
    from app.evaluation.answer_metrics import line_accuracy

    files = {"src/signer.py": SIGNER}
    text = (
        "- `derive_key` builds the key [src/signer.py:182-190].\n"
        "- The `concat` branch hashes salt and key [src/signer.py:151-155].\n"
        "- The salt is stored on `self.salt` [src/signer.py:150-156].\n"
        "- Keys rotate [src/signer.py:1-5].\n"  # names no code: not checkable
        "- `x` elsewhere [other.py:1-2].\n"  # unknown file: not checkable
    )
    assert line_accuracy(text, files) == (3, 2, ["src/signer.py:151-155"])


def test_score_reports_line_accuracy_and_citation_width() -> None:
    score = score_answer(
        "`derive_key` [src/signer.py:182-183]. `derive_key` again [src/signer.py:100-180].",
        [Span("src/signer.py", 71, 220)],
        files={"src/signer.py": SIGNER},
    )
    assert (score.checkable, score.line_accurate, score.inaccurate) == (2, 1, ["src/signer.py:100-180"])
    assert score.median_cited_lines == (2 + 81) / 2
