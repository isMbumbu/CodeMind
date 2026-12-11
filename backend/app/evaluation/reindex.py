"""Index a dataset's repository at the commit its labels were written for.

    python -m app.evaluation.reindex app/evaluation/datasets/codemind.json

Evaluation runs refuse a snapshot at any other commit. Users' indexing always takes the default
branch's head; this pins the clone to the dataset's commit and otherwise runs the same pipeline
(same chunking, embedding and graph), as one index job the API reports like any other. The new
snapshot becomes the repository's active snapshot, as after any re-index.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

from sqlalchemy import select

from app.db.models import IndexJob, Repository
from app.evaluation.run import Dataset
from app.ingestion.fetch import GitCloneFetcher
from app.ingestion.pipeline import run_index_job
from app.worker.tasks import build_deps


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args(argv)
    dataset = Dataset.model_validate_json(args.dataset.read_text())

    deps = build_deps()
    deps = dataclasses.replace(
        deps,
        fetcher=GitCloneFetcher(
            timeout_seconds=deps.settings.clone_timeout_seconds,
            max_file_bytes=deps.settings.max_file_bytes,
            commit=dataset.commit,
        ),
    )
    with deps.session_factory() as db:
        repo = db.scalars(select(Repository).where(Repository.full_name == dataset.repository)).first()
        if repo is None:
            sys.exit(f"{dataset.repository} is not connected; add it in CodeMind first.")
        job = IndexJob(repository_id=repo.id)
        db.add(job)
        db.commit()
        job_id = job.id

    run_index_job(job_id, deps)

    with deps.session_factory() as db:
        done = db.get(IndexJob, job_id)
        assert done is not None
        print(
            f"{dataset.repository} at {dataset.commit[:7]}: {done.status}, "
            f"{done.files_indexed} files, {done.chunks_total} chunks ({done.chunks_reused} reused)"
            + (f" — {done.error}" if done.error else "")
        )


if __name__ == "__main__":
    main()
