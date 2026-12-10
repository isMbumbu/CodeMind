"""Run the evaluation against the live index and print the results as JSON.

    python -m app.evaluation.run app/evaluation/datasets/itsdangerous.json [--k 8]

The dataset names a repository and the commit its labels were written for. The run refuses to
measure a different commit: the labels would not match the code. It uses the configured
embedding model, vector store and settings, exactly as chat does, and never calls a chat model,
so it costs nothing to run.

Methods compared. Each is cut to what chat would send: at most k excerpts within the
ANSWER_CONTEXT_TOKENS budget.
- keyword: BM25 only;
- semantic: vector search only (with the relevance threshold);
- hybrid: both, fused by reciprocal rank (what chat uses);
- hybrid+graph: hybrid, plus the graph's excerpts for definitions the question names, merged
  under the same limit and token budget as chat.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from statistics import mean
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.queries import GraphIndex, impact
from app.analysis.service import graph_index
from app.core.config import Settings, get_settings
from app.core.providers import get_embedder, get_keyword_cache, get_vector_store
from app.db.models import Chunk, Repository, Snapshot
from app.db.session import get_session_factory
from app.embeddings.base import Embedder
from app.evaluation.metrics import (
    Location,
    Span,
    hit,
    micro,
    random_hit,
    recall,
    reciprocal_rank,
    set_score,
)
from app.ingestion.tokens import get_tokenizer
from app.retrieval.graph_context import graph_context, merge
from app.retrieval.keyword import KeywordIndexCache
from app.retrieval.search import RetrievalMethod, RetrievedChunk, keyword_search, retrieve
from app.vectorstore.qdrant_store import QdrantVectorStore

METHODS = ("keyword", "semantic", "hybrid", "hybrid+graph")


class LabelledLocation(BaseModel):
    path: str
    start: int = Field(ge=1)
    end: int = Field(ge=1)


class RetrievalQuestion(BaseModel):
    id: str
    question: str
    # concept: described in words only; named: names a definition, file or setting in code form.
    kind: Literal["concept", "named"]
    relevant: list[LabelledLocation] = Field(min_length=1)
    note: str = ""


class GraphQuestion(BaseModel):
    id: str
    target: str
    dependents: list[str]
    note: str = ""


class UnanswerableQuestion(BaseModel):
    id: str
    question: str
    note: str = ""


class Dataset(BaseModel):
    repository: str
    commit: str
    labelled_by: str
    labelling_rules: list[str]
    retrieval: list[RetrievalQuestion]
    graph: list[GraphQuestion] = []
    # Questions the repository cannot answer at this commit (answer evaluation only).
    unanswerable: list[UnanswerableQuestion] = []


def spans(chunks: list[RetrievedChunk]) -> list[Span]:
    return [Span(c.path, c.start_line, c.end_line) for c in chunks]


def run(dataset: Dataset, k: int) -> dict[str, object]:
    settings = get_settings()
    session_factory = get_session_factory()
    store, embedder, keyword_cache = get_vector_store(), get_embedder(), get_keyword_cache()
    count = get_tokenizer(settings.chat_model).count
    with session_factory() as db:
        repo = db.scalars(select(Repository).where(Repository.full_name == dataset.repository)).first()
        if repo is None or repo.active_snapshot_id is None:
            raise SystemExit(f"{dataset.repository} is not indexed.")
        snapshot = db.get(Snapshot, repo.active_snapshot_id)
        assert snapshot is not None
        if snapshot.commit_sha != dataset.commit:
            raise SystemExit(
                f"{dataset.repository} is indexed at {snapshot.commit_sha[:7]}, but the labels are for "
                f"{dataset.commit[:7]}. Index that commit before evaluating."
            )
        if not snapshot.semantic_ready:
            raise SystemExit(
                "The snapshot's vectors are not complete; semantic and hybrid cannot be measured."
            )
        index = graph_index(db, snapshot.id)
        total_chunks = (
            db.scalar(select(func.count()).select_from(Chunk).where(Chunk.snapshot_id == snapshot.id)) or 0
        )

        rows: list[dict[str, Any]] = []
        for q in dataset.retrieval:
            labels = [Location(x.path, x.start, x.end) for x in q.relevant]
            results = _rank_all(
                db, q.question, snapshot, index, store, embedder, keyword_cache, settings, k, count
            )
            relevant_chunks = _relevant_chunk_count(db, snapshot, labels)
            rows.append(
                {
                    "id": q.id,
                    "kind": q.kind,
                    "random_hit": random_hit(total_chunks, relevant_chunks, k),
                    **{
                        method: {
                            "hit": hit(ranked, labels, k),
                            "recall": recall(ranked, labels, k),
                            "rr": reciprocal_rank(ranked, labels, k),
                            "top": [f"{s.path}:{s.start}-{s.end}" for s in ranked[:3]],
                        }
                        for method, ranked in results.items()
                    },
                }
            )

        graph_scores = []
        graph_rows: list[dict[str, Any]] = []
        for g in dataset.graph:
            if not index.exists(g.target):
                predicted: set[str] = set()
            else:
                predicted = {d.key for d in impact(index, g.target).dependents if d.depth == 1}
            score = set_score(predicted, set(g.dependents))
            graph_scores.append(score)
            graph_rows.append(
                {
                    "id": g.id,
                    "target": g.target,
                    "missing": sorted(set(g.dependents) - predicted),
                    "extra": sorted(predicted - set(g.dependents)),
                }
            )
    total = micro(graph_scores)
    return {
        "repository": dataset.repository,
        "commit": dataset.commit,
        "k": k,
        "chunks_in_snapshot": total_chunks,
        "embedding_model": settings.embedding_model,
        "min_relevance_score": settings.min_relevance_score,
        "answer_context_tokens": settings.answer_context_tokens,
        "questions": len(rows),
        "summary": _summary(rows),
        "graph": {
            "targets": len(graph_rows),
            "precision": total.precision,
            "recall": total.recall,
            "true_positives": total.true_positives,
            "predicted": total.predicted,
            "expected": total.expected,
            "rows": graph_rows,
        },
        "rows": rows,
    }


def _rank_all(
    db: Session,
    question: str,
    snapshot: Snapshot,
    index: GraphIndex,
    store: QdrantVectorStore,
    embedder: Embedder,
    keyword_cache: KeywordIndexCache,
    settings: Settings,
    k: int,
    count: Callable[[str], int],
) -> dict[str, list[Span]]:
    def search(method: RetrievalMethod) -> list[RetrievedChunk]:
        return retrieve(
            db,
            store=store,
            embedder=embedder,
            keyword_cache=keyword_cache,
            snapshot=snapshot,
            query=question,
            top_k=k,
            min_score=settings.min_relevance_score,
            method=method,
        ).chunks

    keyword = keyword_search(db, keyword_cache, snapshot.repository_id, snapshot.id, question, k)
    hybrid = search("hybrid")
    graph = graph_context(db, index, snapshot.id, question)

    def sent(graph_chunks: list[RetrievedChunk], found: list[RetrievedChunk]) -> list[Span]:
        # What chat would send: the same excerpt limit and token budget for every method.
        return spans(merge(graph_chunks, found, limit=k, budget=settings.answer_context_tokens, count=count))

    return {
        "keyword": sent([], keyword),
        "semantic": sent([], search("semantic")),
        "hybrid": sent([], hybrid),
        "hybrid+graph": sent(graph.chunks, hybrid),
    }


def _relevant_chunk_count(db: Session, snapshot: Snapshot, labels: list[Location]) -> int:
    rows = db.execute(
        select(Chunk.path, Chunk.start_line, Chunk.end_line).where(Chunk.snapshot_id == snapshot.id)
    ).all()
    return sum(1 for path, start, end in rows if any(lab.overlaps(path, start, end) for lab in labels))


def _summary(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for subset, kinds in (("all", ("concept", "named")), ("concept", ("concept",)), ("named", ("named",))):
        chosen = [r for r in rows if r["kind"] in kinds]
        if not chosen:
            continue
        out[subset] = {"questions": len(chosen), "random_hit": mean(r["random_hit"] for r in chosen)}
        for method in METHODS:
            out[subset][f"{method}.hit"] = mean(r[method]["hit"] for r in chosen)
            out[subset][f"{method}.recall"] = mean(r[method]["recall"] for r in chosen)
            out[subset][f"{method}.mrr"] = mean(r[method]["rr"] for r in chosen)
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--k", type=int, default=get_settings().retrieval_top_k)
    args = parser.parse_args(argv)
    dataset = Dataset.model_validate_json(args.dataset.read_text())
    started = time.perf_counter()
    result = run(dataset, args.k)
    result["seconds"] = round(time.perf_counter() - started, 1)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
