"""Graph nodes, evidence and impact results as API models, shared by the code-intelligence and
change-analysis endpoints."""

from app.analysis.graph import is_test_path
from app.analysis.queries import Evidence, GraphIndex, ImpactNode, node_path
from app.api.code_schemas import EvidenceOut, ImpactNodeOut, NodeOut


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


def evidence_out(e: Evidence) -> EvidenceOut:
    return EvidenceOut(path=e.path, line=e.line, kind=e.kind, detail=e.detail)


def impact_node_out(index: GraphIndex, n: ImpactNode) -> ImpactNodeOut:
    return ImpactNodeOut(
        node=describe(index, n.key),
        depth=n.depth,
        confidence=n.confidence,
        via=n.via,
        evidence=evidence_out(n.evidence),
    )
