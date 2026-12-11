"""Evaluate answers end to end: retrieval, the chat model, citations and "I don't know".

    python -m app.evaluation.answers app/evaluation/datasets/itsdangerous.json \
        --out answers-itsdangerous.jsonl [--delay 60] [--limit 10]
    python -m app.evaluation.answers --summarize answers-itsdangerous.jsonl

Each question is answered exactly as chat answers it (app/answering/context.py, then
answer_question), against the commit the labels were written for. Every answer is written to
the JSONL file as soon as it exists, with the excerpts the model was sent, so:
- a run stopped by a rate limit resumes where it stopped (questions already answered are skipped);
- every score can be checked by reading the raw answer next to it.

This calls the configured chat model, so it uses model quota: --delay paces the requests, and
--limit answers only the first N questions not yet answered.

Questions:
- answerable: the dataset's retrieval questions (labelled with where the answer is);
- unanswerable: things the repository does not contain at that commit (see the dataset's rules).
Scoring rules are in app/evaluation/answer_metrics.py.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from statistics import mean, median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.answering.context import gather_context
from app.answering.llm import LLMError
from app.answering.service import answer_question
from app.core.config import get_settings
from app.core.providers import get_chat_model, get_embedder, get_keyword_cache, get_vector_store
from app.db.models import Repository, Snapshot, SourceFile
from app.db.session import get_session_factory
from app.evaluation.answer_metrics import score_answer
from app.evaluation.metrics import Location, Span
from app.evaluation.run import Dataset

RETRY_WAITS = (30, 60, 120)


def _questions(dataset: Dataset) -> list[dict[str, Any]]:
    answerable = [
        {
            "id": q.id,
            "question": q.question,
            "answerable": True,
            "kind": q.kind,
            "labels": [(x.path, x.start, x.end) for x in q.relevant],
        }
        for q in dataset.retrieval
    ]
    unanswerable = [
        {"id": q.id, "question": q.question, "answerable": False, "kind": "unanswerable", "labels": []}
        for q in dataset.unanswerable
    ]
    return answerable + unanswerable


def _file_lines(db: Session, snapshot_id: uuid.UUID) -> dict[str, list[str]]:
    rows = db.execute(
        select(SourceFile.path, SourceFile.content).where(SourceFile.snapshot_id == snapshot_id)
    )
    return {path: content.splitlines() for path, content in rows}


def _done(out: Path) -> set[str]:
    if not out.exists():
        return set()
    return {json.loads(line)["id"] for line in out.read_text().splitlines() if line.strip()}


def run(dataset: Dataset, out: Path, delay: float, limit: int | None) -> int:
    settings = get_settings()
    store, embedder, keyword_cache, chat_model = (
        get_vector_store(),
        get_embedder(),
        get_keyword_cache(),
        get_chat_model(),
    )
    done = _done(out)
    todo = [q for q in _questions(dataset) if q["id"] not in done]
    if limit is not None:
        todo = todo[:limit]
    with get_session_factory()() as db:
        repo = db.scalars(select(Repository).where(Repository.full_name == dataset.repository)).first()
        if repo is None or repo.active_snapshot_id is None:
            raise SystemExit(f"{dataset.repository} is not indexed.")
        if repo.private and not settings.chat_is_local:
            raise SystemExit("A private repository is never sent to a hosted model.")
        snapshot = db.get(Snapshot, repo.active_snapshot_id)
        assert snapshot is not None
        if snapshot.commit_sha != dataset.commit:
            raise SystemExit(
                f"{dataset.repository} is indexed at {snapshot.commit_sha[:7]}, but the questions are for "
                f"{dataset.commit[:7]}."
            )
        files = _file_lines(db, snapshot.id)
        answered = 0
        for n, q in enumerate(todo):
            if n:
                time.sleep(delay)
            context = gather_context(
                db,
                store=store,
                embedder=embedder,
                keyword_cache=keyword_cache,
                settings=settings,
                snapshot=snapshot,
                question=q["question"],
            )
            started = time.perf_counter()
            for attempt, wait in enumerate((0, *RETRY_WAITS)):
                time.sleep(wait)
                try:
                    answer = answer_question(
                        q["question"], context.chunks, chat_model, (), context.graph.facts
                    )
                    break
                except LLMError as exc:
                    print(f"{q['id']}: {exc} (attempt {attempt + 1})", file=sys.stderr)
            else:
                print(f"Stopped at {q['id']}: the model kept failing. Run again to resume.", file=sys.stderr)
                return answered
            sent = [Span(c.path, c.start_line, c.end_line) for c in context.chunks]
            labels = [Location(*lab) for lab in q["labels"]]
            score = score_answer(answer.text, sent, labels, files)
            record = {
                **q,
                "repository": dataset.repository,
                "commit": dataset.commit,
                "chat_model": settings.chat_model,
                "retrieval": context.retrieval.mode,
                "sent": [f"{s.path}:{s.start}-{s.end}" for s in sent],
                "graph_facts": len(context.graph.facts),
                "scope": answer.scope,
                "seconds": round(time.perf_counter() - started, 1),
                "answer": answer.text,
                "score": asdict(score),
            }
            with out.open("a") as f:
                f.write(json.dumps(record) + "\n")
            answered += 1
            print(f"{q['id']}: {score.citations} citations, {score.grounded} grounded", file=sys.stderr)
    return answered


def _span(text: str) -> Span:
    path, lines = text.rsplit(":", 1)
    start, end = lines.split("-")
    return Span(path, int(start), int(end))


def rescore(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Score saved answers again with the current rules, against the files at their commit."""
    files: dict[tuple[str, str], dict[str, list[str]]] = {}
    with get_session_factory()() as db:
        for r in records:
            key = (r["repository"], r["commit"])
            if key not in files:
                snapshot_id = db.scalar(
                    select(Snapshot.id)
                    .join(Repository, Repository.id == Snapshot.repository_id)
                    .where(Repository.full_name == r["repository"], Snapshot.commit_sha == r["commit"])
                    .limit(1)
                )
                if snapshot_id is None:
                    raise SystemExit(
                        f"No snapshot of {r['repository']} at {r['commit'][:7]} to rescore against."
                    )
                files[key] = _file_lines(db, snapshot_id)
    return [
        r
        | {
            "score": asdict(
                score_answer(
                    r["answer"],
                    [_span(s) for s in r["sent"]],
                    [Location(*lab) for lab in r["labels"]],
                    files[(r["repository"], r["commit"])],
                )
            )
        }
        for r in records
    ]


def _verdict_summary(
    answerable: list[dict[str, Any]], unanswerable: list[dict[str, Any]], verdicts: dict[str, dict[str, str]]
) -> dict[str, Any]:
    flagged = [r for r in answerable if r["score"]["admits_missing"]]
    to_read = [r["id"] for r in [*unanswerable, *flagged] if r["id"] not in verdicts]
    read_u = [verdicts[r["id"]]["verdict"] for r in unanswerable if r["id"] in verdicts]
    retrieved = [r for r in answerable if r["score"]["context_had_label"] and r["id"] in verdicts]
    return {
        "unread": to_read,
        # Unanswerable: declining (fully or in part) is correct; describing the feature is not.
        "unanswerable_declined": _rate([v in ("declined", "partly_declined") for v in read_u]),
        "unanswerable_asserted_absent_feature": [
            r["id"]
            for r in unanswerable
            if verdicts.get(r["id"], {}).get("verdict") == "asserted_absent_feature"
        ],
        # Answerable, and the answer was in the excerpts, yet the model declined: a wrong "I don't know".
        "wrong_declines": [
            r["id"] for r in retrieved if verdicts[r["id"]]["verdict"] in ("declined", "partly_declined")
        ],
    }


def _rate(values: list[bool]) -> float | None:
    return round(mean(values), 3) if values else None


VERDICTS = ("declined", "partly_declined", "answered", "asserted_absent_feature")


def summarize(
    records: list[dict[str, Any]], verdicts: dict[str, dict[str, str]] | None = None
) -> dict[str, Any]:
    """Aggregate scores. Rates are over questions unless they say citations.

    `verdicts` are read, not computed: for a question id, what the answer did about missing
    evidence (one of VERDICTS) and the sentence that shows it. Every unanswerable answer and every
    flagged answerable one should have one; the summary lists those still unread."""
    verdicts = verdicts or {}
    answerable = [r for r in records if r["answerable"]]
    unanswerable = [r for r in records if not r["answerable"]]
    citations = sum(r["score"]["citations"] for r in records)
    grounded = sum(r["score"]["grounded"] for r in records)
    had_label = [r for r in answerable if r["score"]["context_had_label"]]
    label_citations = sum(r["score"]["label_citations"] for r in answerable)
    checkable = sum(r["score"].get("checkable") or 0 for r in records)
    line_accurate = sum(r["score"].get("line_accurate") or 0 for r in records)
    widths = [r["score"]["median_cited_lines"] for r in records if r["score"].get("median_cited_lines")]
    answerable_citations = sum(r["score"]["citations"] for r in answerable)
    return {
        "questions": len(records),
        "repositories": sorted({r["repository"] for r in records}),
        "chat_models": sorted({r["chat_model"] for r in records}),
        "citations": {
            "total": citations,
            # Of all citations, the share pointing at lines the model was actually sent.
            "grounded_rate": round(grounded / citations, 3) if citations else None,
            # Of citations whose sentence names code, the share whose cited lines contain that code.
            "line_accurate_rate": round(line_accurate / checkable, 3) if checkable else None,
            "checkable_share": round(checkable / citations, 3) if citations else None,
            "median_cited_lines": median(widths) if widths else None,
            "inaccurate": [
                {"id": r["id"], "cited": r["score"]["inaccurate"]}
                for r in records
                if r["score"].get("inaccurate")
            ],
            "ungrounded": [
                {"id": r["id"], "cited": r["score"]["ungrounded"]}
                for r in records
                if r["score"]["ungrounded"]
            ],
        },
        "answerable": {
            "questions": len(answerable),
            "answered_with_citations": _rate([r["score"]["citations"] > 0 for r in answerable]),
            # Cites the labelled answer location (a lower bound: other code can be relevant too).
            "cites_answer_location": _rate([bool(r["score"]["hits_label"]) for r in answerable]),
            # The same, only where retrieval put the answer in front of the model: separates
            # answering misses from retrieval misses.
            "cites_answer_location_when_retrieved": _rate(
                [bool(r["score"]["hits_label"]) for r in had_label]
            ),
            "retrieved_answer_location": _rate([bool(r["score"]["context_had_label"]) for r in answerable]),
            "citation_precision_vs_labels": round(label_citations / answerable_citations, 3)
            if answerable_citations
            else None,
            # Mentions missing evidence although retrieval put the answer in front of the model.
            # A flag, not a verdict: good answers also mention their limits (see verdicts).
            "flagged_missing_when_retrieved": [
                r["id"]
                for r in answerable
                if r["score"]["admits_missing"] and r["score"]["context_had_label"]
            ],
            "flagged_missing_not_retrieved": [
                r["id"]
                for r in answerable
                if r["score"]["admits_missing"] and not r["score"]["context_had_label"]
            ],
        },
        "verdicts": _verdict_summary(answerable, unanswerable, verdicts),
        "unanswerable": {
            "questions": len(unanswerable),
            # Said plainly that the code shown does not contain it.
            "admits_missing_evidence": _rate([r["score"]["admits_missing"] for r in unanswerable]),
            "ids_not_admitted": [r["id"] for r in unanswerable if not r["score"]["admits_missing"]],
        },
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("dataset", type=Path, nargs="?")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--delay", type=float, default=20.0, help="seconds between questions")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--summarize", type=Path, nargs="+", help="JSONL files to aggregate")
    parser.add_argument("--rescore", action="store_true", help="with --summarize: score again from the files")
    parser.add_argument(
        "--verdicts", type=Path, help="with --summarize: JSON of read verdicts by question id"
    )
    args = parser.parse_args(argv)
    if args.summarize:
        records = [
            json.loads(line) for path in args.summarize for line in path.read_text().splitlines() if line
        ]
        if args.rescore:
            records = rescore(records)
        verdicts = json.loads(args.verdicts.read_text()) if args.verdicts else None
        json.dump(summarize(records, verdicts), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    if not args.dataset or not args.out:
        parser.error("give a dataset and --out, or --summarize")
    dataset = Dataset.model_validate_json(args.dataset.read_text())
    answered = run(dataset, args.out, args.delay, args.limit)
    print(f"Answered {answered} questions; results in {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
