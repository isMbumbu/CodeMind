"""Build, store and load the code graph of a snapshot.

Facts are extracted per file and kept on the file row, so an unchanged file in the next snapshot is
never parsed again. The linked graph is stored as one JSON document per snapshot and kept in a
small in-process cache; snapshots indexed before analysis existed get their graph on first use.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.extract import ANALYZED_LANGUAGES, extract_facts
from app.analysis.facts import ANALYZER_VERSION, FileFacts
from app.analysis.graph import CodeGraph, build_graph
from app.analysis.queries import GraphIndex
from app.analysis.serialize import graph_from_json, graph_to_json
from app.db.models import SnapshotGraph, SourceFile, utcnow

logger = logging.getLogger(__name__)

CONFIG_NAMES = ("tsconfig.json", "jsconfig.json")
CACHE_SIZE = 8


def analyze_file(path: str, language: str, content: str) -> FileFacts | None:
    """Facts for one file; a parser failure is recorded on the facts instead of raised."""
    if language not in ANALYZED_LANGUAGES:
        return None
    try:
        return extract_facts(path, language, content)
    except Exception as exc:  # an analyzer bug must never fail indexing
        logger.warning("Analysis of %s failed: %s", path, exc)
        return FileFacts(path=path, language=language, error=f"analysis failed: {type(exc).__name__}")


def is_config(path: str) -> bool:
    return path.rsplit("/", 1)[-1] in CONFIG_NAMES


@dataclass(frozen=True)
class GraphStats:
    files: int
    symbols: int
    edges: int
    build_ms: int


def store_graph(
    db: Session, snapshot_id: uuid.UUID, facts: dict[str, FileFacts], configs: dict[str, str]
) -> tuple[CodeGraph, GraphStats]:
    """Link `facts` into a graph and store it for the snapshot (the caller commits)."""
    started = time.perf_counter()
    graph = build_graph(facts, configs)
    data = graph_to_json(graph)
    stats = GraphStats(
        len(facts), len(graph.symbols), len(graph.edges), int((time.perf_counter() - started) * 1000)
    )
    row = db.get(SnapshotGraph, snapshot_id)
    if row is None:
        row = SnapshotGraph(snapshot_id=snapshot_id)
        db.add(row)
    row.analyzer_version = ANALYZER_VERSION
    row.data = data
    row.file_count, row.symbol_count, row.edge_count = stats.files, stats.symbols, stats.edges
    row.build_ms = stats.build_ms
    row.built_at = utcnow()
    _cache.put(snapshot_id, GraphIndex(graph))
    return graph, stats


def rebuild_graph(db: Session, snapshot_id: uuid.UUID) -> CodeGraph:
    """Build the graph from the snapshot's files, extracting facts only where they are missing or
    were produced by an older analyzer, and store both."""
    facts: dict[str, FileFacts] = {}
    configs: dict[str, str] = {}
    for row in db.scalars(select(SourceFile).where(SourceFile.snapshot_id == snapshot_id)):
        if is_config(row.path):
            configs[row.path] = row.content
        if row.language not in ANALYZED_LANGUAGES:
            continue
        if row.facts and row.facts_version == ANALYZER_VERSION:
            facts[row.path] = FileFacts.from_json(row.facts)
            continue
        found = analyze_file(row.path, row.language, row.content)
        if found is not None:
            row.facts, row.facts_version = found.to_json(), ANALYZER_VERSION
            facts[row.path] = found
    graph, stats = store_graph(db, snapshot_id, facts, configs)
    db.commit()
    logger.info(
        "Built the code graph of snapshot %s: %d files, %d definitions, %d edges in %d ms",
        snapshot_id,
        stats.files,
        stats.symbols,
        stats.edges,
        stats.build_ms,
    )
    return graph


def graph_index(db: Session, snapshot_id: uuid.UUID) -> GraphIndex:
    """The snapshot's graph, from the cache, the database or (first use) built now."""
    cached = _cache.get(snapshot_id)
    if cached is not None:
        return cached
    row = db.get(SnapshotGraph, snapshot_id)
    if row is not None and row.analyzer_version == ANALYZER_VERSION:
        index = GraphIndex(graph_from_json(row.data))
        _cache.put(snapshot_id, index)
        return index
    graph = rebuild_graph(db, snapshot_id)
    return _cache.get(snapshot_id) or GraphIndex(graph)


class _IndexCache:
    """A few recently used graphs per process: building the adjacency lists costs a JSON parse."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.items: OrderedDict[uuid.UUID, GraphIndex] = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key: uuid.UUID) -> GraphIndex | None:
        with self.lock:
            index = self.items.get(key)
            if index is not None:
                self.items.move_to_end(key)
            return index

    def put(self, key: uuid.UUID, index: GraphIndex) -> None:
        with self.lock:
            self.items[key] = index
            self.items.move_to_end(key)
            while len(self.items) > self.size:
                self.items.popitem(last=False)

    def clear(self) -> None:
        with self.lock:
            self.items.clear()


_cache = _IndexCache(CACHE_SIZE)


def clear_cache() -> None:
    _cache.clear()


def snapshot_facts(db: Session, snapshot_id: uuid.UUID) -> tuple[dict[str, FileFacts], dict[str, str]]:
    """Every analysed file's facts in the snapshot, and its tsconfig/jsconfig files."""
    graph_index(db, snapshot_id)  # brings stored facts up to the current analyzer first
    facts: dict[str, FileFacts] = {}
    rows = db.execute(
        select(SourceFile.path, SourceFile.facts).where(
            SourceFile.snapshot_id == snapshot_id,
            SourceFile.facts.is_not(None),
            SourceFile.facts_version == ANALYZER_VERSION,
        )
    )
    for path, raw in rows:
        if raw:
            facts[path] = FileFacts.from_json(raw)
    configs = {
        path: content
        for path, content in db.execute(
            select(SourceFile.path, SourceFile.content).where(SourceFile.snapshot_id == snapshot_id)
        )
        if is_config(path)
    }
    return facts, configs
