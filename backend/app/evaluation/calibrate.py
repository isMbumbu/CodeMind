"""Calibrate MIN_RELEVANCE_SCORE: what a cosine-similarity cut-off would keep and what it would drop.

    python -m app.evaluation.calibrate app/evaluation/datasets/itsdangerous.json \
        app/evaluation/datasets/codemind.json [--offtopic app/evaluation/offtopic.json]

For every question, vector search returns its top POOL chunks with no cut-off, and each chunk is
marked relevant if it overlaps a labelled answer location. Three kinds of question are scored:
- answerable: the dataset's retrieval questions; a cut-off must keep their relevant chunks;
- unanswerable: on-topic questions about something the repository does not contain;
- off-topic: questions unrelated to any code (a shared list), which a cut-off would ideally stop
  before the chat model is called.

The output is a sweep over cut-offs. It reports how many relevant chunks each one keeps, and how
many questions of each kind still have at least one chunk left. No chat model is called.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select

from app.core.config import get_settings
from app.core.providers import get_embedder, get_vector_store
from app.db.models import Repository, Snapshot
from app.db.session import get_session_factory
from app.evaluation.metrics import Location
from app.evaluation.run import Dataset
from app.retrieval.search import semantic_search

Kind = Literal["answerable", "unanswerable", "offtopic"]
POOL = 16  # twice the default top_k: the candidates hybrid search draws from each method
CUTOFFS = tuple(round(0.05 * i, 2) for i in range(2, 15))  # 0.10 to 0.70


class OffTopicSet(BaseModel):
    written_by: str
    questions: list[str]


@dataclass(frozen=True)
class Scored:
    repository: str
    kind: Kind
    id: str
    scores: tuple[float, ...]  # descending, the top POOL
    relevant: tuple[bool, ...]  # parallel to scores


def sweep(rows: Sequence[Scored], cutoffs: Sequence[float] = CUTOFFS) -> list[dict[str, Any]]:
    """For each cut-off: relevant chunks kept, and per kind the questions left with any chunk.
    For answerable questions it also counts those left with a relevant chunk."""
    relevant = [
        s for r in rows if r.kind == "answerable" for s, f in zip(r.scores, r.relevant, strict=True) if f
    ]
    out = []
    for cut in cutoffs:
        entry: dict[str, Any] = {
            "cutoff": cut,
            "relevant_chunks_kept": sum(s >= cut for s in relevant),
            "relevant_chunks": len(relevant),
        }
        for kind in ("answerable", "unanswerable", "offtopic"):
            chosen = [r for r in rows if r.kind == kind]
            if chosen:
                entry[f"{kind}_with_any_chunk"] = sum(bool(r.scores) and r.scores[0] >= cut for r in chosen)
                entry[f"{kind}_questions"] = len(chosen)
        answerable = [r for r in rows if r.kind == "answerable"]
        if answerable:
            entry["answerable_with_relevant_chunk"] = sum(
                any(f and s >= cut for s, f in zip(r.scores, r.relevant, strict=True)) for r in answerable
            )
        out.append(entry)
    return out


def top_scores(rows: Sequence[Scored]) -> dict[str, dict[str, float]]:
    """The best score per question, by kind: where each kind of question starts."""
    out = {}
    for kind in ("answerable", "unanswerable", "offtopic"):
        tops = sorted(r.scores[0] for r in rows if r.kind == kind and r.scores)
        if tops:
            out[kind] = {"questions": len(tops), "min": tops[0], "median": median(tops), "max": tops[-1]}
    return out


def separable(rows: Sequence[Scored]) -> bool:
    """True if some cut-off keeps a chunk for every answerable question and none for any off-topic one."""
    answerable = [r.scores[0] for r in rows if r.kind == "answerable" and r.scores]
    offtopic = [r.scores[0] for r in rows if r.kind == "offtopic" and r.scores]
    return bool(answerable and offtopic) and max(offtopic) < min(answerable)


def score_dataset(dataset: Dataset, offtopic: Sequence[str]) -> list[Scored]:
    store, embedder = get_vector_store(), get_embedder()
    with get_session_factory()() as db:
        repo = db.scalars(select(Repository).where(Repository.full_name == dataset.repository)).first()
        if repo is None or repo.active_snapshot_id is None:
            raise SystemExit(f"{dataset.repository} is not indexed.")
        snapshot = db.get(Snapshot, repo.active_snapshot_id)
        assert snapshot is not None
        if snapshot.commit_sha != dataset.commit:
            raise SystemExit(
                f"{dataset.repository} is indexed at {snapshot.commit_sha[:7]}, but the labels are for "
                f"{dataset.commit[:7]}. Index that commit before calibrating."
            )
        questions: list[tuple[Kind, str, str, list[Location]]] = [
            ("answerable", q.id, q.question, [Location(x.path, x.start, x.end) for x in q.relevant])
            for q in dataset.retrieval
        ]
        questions += [("unanswerable", q.id, q.question, []) for q in dataset.unanswerable]
        questions += [("offtopic", f"off{i + 1}", q, []) for i, q in enumerate(offtopic)]
        rows = []
        for kind, qid, question, labels in questions:
            hits = semantic_search(
                db,
                store=store,
                embedder=embedder,
                repository_id=snapshot.repository_id,
                snapshot_id=snapshot.id,
                query=question,
                top_k=POOL,
                min_score=0.0,
            )
            rows.append(
                Scored(
                    repository=dataset.repository,
                    kind=kind,
                    id=qid,
                    scores=tuple(round(h.score or 0.0, 4) for h in hits),  # vector hits always have a score
                    relevant=tuple(
                        any(lab.overlaps(h.path, h.start_line, h.end_line) for lab in labels) for h in hits
                    ),
                )
            )
    return rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("datasets", type=Path, nargs="+")
    parser.add_argument("--offtopic", type=Path, default=Path("app/evaluation/offtopic.json"))
    args = parser.parse_args(argv)
    offtopic = OffTopicSet.model_validate_json(args.offtopic.read_text())
    settings = get_settings()
    by_repo: dict[str, list[Scored]] = {}
    for path in args.datasets:
        dataset = Dataset.model_validate_json(path.read_text())
        # Off-topic questions are scored once per repository, with that repository's first dataset.
        extra = offtopic.questions if dataset.repository not in by_repo else []
        by_repo.setdefault(dataset.repository, []).extend(score_dataset(dataset, extra))
    result = {
        "embedding_model": settings.embedding_model,
        "current_cutoff": settings.min_relevance_score,
        "pool": POOL,
        "repositories": {
            repo: {"top_scores": top_scores(rows), "separable": separable(rows), "sweep": sweep(rows)}
            for repo, rows in by_repo.items()
        },
        "rows": [r.__dict__ for rows in by_repo.values() for r in rows],
    }
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
