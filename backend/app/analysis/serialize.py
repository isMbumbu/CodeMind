"""A CodeGraph as JSON, so a snapshot's graph is built once and stored with it."""

import json
from dataclasses import asdict
from typing import Any

from app.analysis.facts import ANALYZER_VERSION, Symbol
from app.analysis.graph import CodeGraph, Edge, RouteNode, UnmatchedRequest

FORMAT = 1


def graph_to_json(graph: CodeGraph) -> str:
    data: dict[str, Any] = {
        "format": FORMAT,
        "analyzer": ANALYZER_VERSION,
        "files": graph.files,
        "symbols": [{"key": k, "path": p, **asdict(s)} for k, (p, s) in graph.symbols.items()],
        "routes": [asdict(r) for r in graph.routes.values()],
        "edges": [[e.kind, e.source, e.target, e.confidence, e.path, e.line, e.detail] for e in graph.edges],
        "unmatched_requests": [asdict(u) for u in graph.unmatched_requests],
        "entry_points": [list(e) for e in graph.entry_points],
        "models": graph.models,
        "parse_errors": graph.parse_errors,
    }
    return json.dumps(data, separators=(",", ":"))


def graph_from_json(raw: str) -> CodeGraph:
    data: dict[str, Any] = json.loads(raw)
    graph = CodeGraph()
    graph.files = data["files"]
    for item in data["symbols"]:
        key, path = item.pop("key"), item.pop("path")
        graph.symbols[key] = (path, Symbol(**item))
    graph.routes = {r["key"]: RouteNode(**r) for r in data["routes"]}
    graph.edges = [Edge(k, s, t, c, p, line, d) for k, s, t, c, p, line, d in data["edges"]]
    graph.unmatched_requests = [UnmatchedRequest(**u) for u in data["unmatched_requests"]]
    graph.entry_points = [(p, k, line, d) for p, k, line, d in data["entry_points"]]
    graph.models = data["models"]
    graph.parse_errors = data["parse_errors"]
    return graph
