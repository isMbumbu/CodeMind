"""Code intelligence over the active snapshot's graph: summary and assessments, search, change
impact and flow traces. Everything returned is derived from static analysis and cites the file
and line it rests on; nothing here calls a language model."""

import uuid
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.facts import ANALYZER_VERSION
from app.analysis.graph import is_test_path
from app.analysis.queries import (
    Evidence,
    GraphIndex,
    ImpactNode,
    TraceNode,
    assess,
    find_nodes,
    impact,
    node_path,
    trace,
)
from app.analysis.service import graph_index
from app.api.code_schemas import (
    CoveringTestOut,
    EvidenceOut,
    FindingOut,
    GraphSummaryOut,
    ImpactNodeOut,
    ImpactOut,
    NodeOut,
    RouteOut,
    SideEffectOut,
    TraceNodeOut,
    TraceOut,
)
from app.api.deps import get_viewer, readable_repository
from app.auth.service import Viewer
from app.db.models import Repository, SourceFile
from app.db.session import get_db

router = APIRouter(tags=["code intelligence"])

KEY_HELP = "A node key, e.g. sym:app/main.py#create_app or file:app/main.py"


def _index(db: Session, viewer: Viewer, repository_id: uuid.UUID) -> tuple[Repository, GraphIndex]:
    repo = readable_repository(db, viewer, repository_id)
    if repo.active_snapshot_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The repository is not ready (status: {repo.status}).")
    return repo, graph_index(db, repo.active_snapshot_id)


def describe(index: GraphIndex, key: str) -> NodeOut:
    graph = index.graph
    if key in graph.symbols:
        path, s = graph.symbols[key]
        return NodeOut(
            key=key,
            type="symbol",
            name=s.qualname,
            kind=s.kind,
            path=path,
            line=s.start_line,
            end_line=s.end_line,
            signature=s.signature or None,
            test=is_test_path(path),
        )
    if key in graph.routes:
        r = graph.routes[key]
        return NodeOut(key=key, type="route", name=f"{r.method} {r.path}", path=r.file, line=r.line)
    if key.startswith("file:"):
        path = key[5:]
        return NodeOut(key=key, type="file", name=path.rsplit("/", 1)[-1], path=path, test=is_test_path(path))
    if key.startswith("env:"):
        return NodeOut(key=key, type="env", name=key[4:])
    if key.startswith("ext:"):
        return NodeOut(key=key, type="external", name=key[4:])
    # A key the graph does not know (e.g. a stale link): describe it from its shape.
    return NodeOut(key=key, type="symbol", name=key.split("#", 1)[-1], path=node_path(key))


def _evidence(e: Evidence) -> EvidenceOut:
    return EvidenceOut(path=e.path, line=e.line, kind=e.kind, detail=e.detail)


def _impact_node(index: GraphIndex, n: ImpactNode) -> ImpactNodeOut:
    return ImpactNodeOut(
        node=describe(index, n.key),
        depth=n.depth,
        confidence=n.confidence,
        via=n.via,
        evidence=_evidence(n.evidence),
    )


def _trace_node(index: GraphIndex, n: TraceNode) -> TraceNodeOut:
    return TraceNodeOut(
        node=describe(index, n.key),
        confidence=n.confidence,
        evidence=_evidence(n.evidence) if n.evidence else None,
        repeated=n.repeated,
        children=[_trace_node(index, c) for c in n.children],
    )


@router.get("/repositories/{repository_id}/graph", response_model=GraphSummaryOut)
def graph_summary(
    repository_id: uuid.UUID, db: Session = Depends(get_db), viewer: Viewer = Depends(get_viewer)
) -> GraphSummaryOut:
    """What static analysis found: definitions, relationships, routes, entry points and findings."""
    repo, index = _index(db, viewer, repository_id)
    graph = index.graph
    kinds = Counter(e.kind for e in graph.edges if e.kind != "contains")
    callers = Counter(e.target for e in graph.edges if e.kind == "http_request" and not is_test_path(e.path))
    tested_routes = {e.target for e in graph.edges if e.kind == "http_request" and is_test_path(e.path)}
    files_total = db.scalar(
        select(func.count()).select_from(SourceFile).where(SourceFile.snapshot_id == repo.active_snapshot_id)
    )
    findings = [
        FindingOut(
            kind=f.kind,
            confidence=f.confidence,
            message=f.message,
            nodes=[describe(index, k) for k in f.nodes],
            path=f.path,
            line=f.line,
        )
        for f in assess(index)
    ]
    return GraphSummaryOut(
        analyzer_version=ANALYZER_VERSION,
        commit_sha=repo.commit_sha,
        files_analyzed=len(graph.files),
        files_total=files_total or 0,
        symbols=len(graph.symbols),
        edges=dict(sorted(kinds.items())),
        inferred_edges=sum(1 for e in graph.edges if e.confidence == "inferred"),
        routes=[
            RouteOut(
                key=r.key,
                method=r.method,
                path=r.path,
                file=r.file,
                line=r.line,
                handler=describe(index, r.handler) if r.handler else None,
                callers=callers[r.key],
                tested=r.key in tested_routes,
            )
            for r in sorted(graph.routes.values(), key=lambda r: (r.path, r.method))
        ],
        entry_points=[
            NodeOut(key=f"file:{p}", type="file", name=detail, kind=kind, path=p, line=line)
            for p, kind, line, detail in graph.entry_points
        ],
        findings=findings,
        external_services=sorted({e.target[4:] for e in graph.edges if e.kind == "external_call"}),
        env_vars=sorted({e.target[4:] for e in graph.edges if e.kind == "reads_env"}),
        imports=sorted(
            (e.source[5:], e.target[5:])
            for e in graph.edges
            if e.kind == "imports" and not is_test_path(e.source[5:]) and not is_test_path(e.target[5:])
        ),
    )


@router.get("/repositories/{repository_id}/graph/search", response_model=list[NodeOut])
def search_nodes(
    repository_id: uuid.UUID,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
) -> list[NodeOut]:
    """Definitions and files matching a name, best matches first."""
    _repo, index = _index(db, viewer, repository_id)
    return [describe(index, k) for k in find_nodes(index, q, limit)]


@router.get("/repositories/{repository_id}/impact", response_model=ImpactOut)
def change_impact(
    repository_id: uuid.UUID,
    target: str = Query(min_length=5, max_length=1200, description=KEY_HELP),
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
) -> ImpactOut:
    """What a change to a file or definition can affect, and which tests reach it."""
    repo, index = _index(db, viewer, repository_id)
    if not index.exists(target):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That file or definition is not in the code graph.")
    result = impact(index, target)
    return ImpactOut(
        target=describe(index, target),
        contains=len(result.seeds) - 1,
        dependents=[_impact_node(index, n) for n in result.dependents],
        routes=[_impact_node(index, n) for n in result.routes],
        frontend_callers=[_impact_node(index, n) for n in result.frontend_callers],
        tests=[
            CoveringTestOut(
                test_file=t.test_file,
                covers=describe(index, t.covers),
                direct=t.direct,
                evidence=_evidence(t.evidence),
                confidence=t.confidence,
            )
            for t in result.tests
        ],
        untested_dependents=[describe(index, k) for k in result.untested_dependents],
        side_effects=[
            SideEffectOut(
                node=describe(index, e.target),
                evidence=EvidenceOut(path=e.path, line=e.line, kind=e.kind, detail=e.detail),
            )
            for e in result.side_effects
        ],
        entry_points=sorted({p for p, *_ in result.entry_points}),
        truncated=result.truncated,
        commit_sha=repo.commit_sha,
    )


@router.get("/repositories/{repository_id}/trace", response_model=TraceOut)
def flow_trace(
    repository_id: uuid.UUID,
    start: str = Query(min_length=5, max_length=1200, description=KEY_HELP),
    depth: int = Query(default=8, ge=1, le=12),
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
) -> TraceOut:
    """What runs from a definition or route onwards, across the frontend/backend boundary."""
    repo, index = _index(db, viewer, repository_id)
    if not index.exists(start):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That definition or route is not in the code graph.")
    root, truncated = trace(index, start, depth)
    return TraceOut(root=_trace_node(index, root), truncated=truncated, commit_sha=repo.commit_sha)
