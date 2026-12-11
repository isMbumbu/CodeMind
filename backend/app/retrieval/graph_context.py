"""Graph-aware retrieval: when a question names a definition, add what the code graph knows.

Vector and keyword search find text that resembles the question. A question such as "what calls
`answer_question`?" is answered by structure instead: where the definition is and which code
calls it. For every definition the question names in code form (backticks, snake_case, camelCase,
PascalCase, dotted or with "()"), this module adds:

- the chunks holding the definition, the next steps of its call path (what it calls, through
  frontend requests to the route handlers that serve them) and a few of its call sites, so the
  answer can cite them like any other excerpt;
- short facts from static analysis (what it calls, its callers, the route it handles, tests that
  call it), each with a file and line.

Plain words are never matched to definitions ("chat" stays a word), so ordinary questions are
unchanged.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.graph import is_test_path
from app.analysis.queries import GraphIndex, TraceNode, trace
from app.db.models import Chunk
from app.retrieval.search import RetrievedChunk

MAX_NAMED = 3  # definitions per question
MAX_CANDIDATES = 3  # a name defined in more places than this is too ambiguous to add
MAX_CALL_SITES = 3  # call-site excerpts per definition
MAX_LISTED = 8  # callers listed in the facts
MAX_PATH_STEPS = 3  # call-path definitions added per named definition
PATH_DEPTH = 3  # how far along the call path steps are taken from
# Edges that move along a path. `contains` (a class and its methods) is structure, not a step.
PATH_KINDS = frozenset({"calls", "renders", "http_request", "handles"})
# Definitions that run code. A call to a class only constructs it (a model, an enum, an error).
STEP_KINDS = frozenset({"function", "method", "variable"})
GRAPH_SHARE = 0.6  # of the excerpt budget, when search also found something

_BACKTICK = re.compile(r"`([^`\s]+)`")
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(\(\))?")
_CAMEL = re.compile(r"[a-z][A-Z]|[A-Z][a-z0-9]+[A-Z]")


@dataclass
class GraphContext:
    chunks: list[RetrievedChunk] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)


def code_names(question: str) -> list[str]:
    """Names in the question written as code, in order of appearance."""
    names: list[str] = []
    for match in _BACKTICK.finditer(question):
        names.append(match.group(1).removesuffix("()"))
    for match in _TOKEN.finditer(_BACKTICK.sub(" ", question)):
        token = match.group(0)
        bare = token.removesuffix("()")
        looks_like_code = (
            token.endswith("()") or "_" in bare.strip("_") or "." in bare or bool(_CAMEL.search(bare))
        )
        if looks_like_code:
            names.append(bare)
    return list(dict.fromkeys(names))


def find_definitions(index: GraphIndex, name: str) -> list[str]:
    """Symbol keys defined under this name (or dotted qualname suffix), non-test first."""
    found = []
    for key, (path, symbol) in index.graph.symbols.items():
        if name in (symbol.name, symbol.qualname) or ("." in name and symbol.qualname.endswith(name)):
            found.append((is_test_path(path), path, symbol.start_line, key))
    found.sort()
    non_test = [f for f in found if not f[0]]
    return [f[3] for f in (non_test or found)]


def path_steps(index: GraphIndex, key: str, limit: int = MAX_PATH_STEPS) -> list[TraceNode]:
    """The definitions most worth reading on the call path from `key`: nearest steps first and,
    at the same distance, the larger definitions first (they do the work; small helpers and
    constructors rarely explain a path). Calls that only construct a class, tests and nodes
    without code are skipped; a route is passed through to the handler that serves it, and a
    component or class to the methods it contains."""
    root, _ = trace(index, key, max_depth=PATH_DEPTH)
    candidates: list[tuple[int, int, int, TraceNode]] = []
    frontier = [(child, 1) for child in root.children]
    order = 0
    while frontier:
        node, depth = frontier.pop(0)
        if node.repeated or node.evidence is None:
            continue
        if node.evidence.kind == "contains":  # a component's or class's own methods: look inside
            frontier.extend((child, depth) for child in node.children)
            continue
        if node.evidence.kind not in PATH_KINDS:
            continue
        frontier.extend((child, depth + 1) for child in node.children)
        located = index.graph.symbols.get(node.key)
        if located is None:  # a route: its handler is the next step
            continue
        path, symbol = located
        if symbol.kind in STEP_KINDS and not is_test_path(path):
            order += 1
            candidates.append((depth, -(symbol.end_line - symbol.start_line), order, node))
    candidates.sort(key=lambda c: c[:3])
    return [c[3] for c in candidates[:limit]]


def _chunks_at(
    db: Session, snapshot_id: uuid.UUID, path: str, start: int, end: int, limit: int
) -> list[Chunk]:
    return list(
        db.scalars(
            select(Chunk)
            .where(
                Chunk.snapshot_id == snapshot_id,
                Chunk.path == path,
                Chunk.start_line <= end,
                Chunk.end_line >= start,
            )
            .order_by(Chunk.start_line)
            .limit(limit)
        )
    )


def _retrieved(chunk: Chunk, name: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk.id,
        path=chunk.path,
        language=chunk.language,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        text=chunk.text,
        score=None,
        matched_terms=(name,),
    )


def _label(index: GraphIndex, key: str) -> str:
    if key in index.graph.symbols:
        path, symbol = index.graph.symbols[key]
        return f"{symbol.qualname} ({path}:{symbol.start_line})"
    if key.startswith("file:"):
        return key[5:]
    return key


def graph_context(db: Session, index: GraphIndex, snapshot_id: uuid.UUID, question: str) -> GraphContext:
    out = GraphContext()
    chunk_ids: set[uuid.UUID] = set()

    def add(chunks: list[Chunk], name: str) -> None:
        for chunk in chunks:
            if chunk.id not in chunk_ids:
                chunk_ids.add(chunk.id)
                out.chunks.append(_retrieved(chunk, name))

    for name in code_names(question):
        if len(out.names) >= MAX_NAMED:
            break
        keys = find_definitions(index, name)
        if not keys or len(keys) > MAX_CANDIDATES:
            continue
        out.names.append(name)
        for key in keys:
            path, symbol = index.graph.symbols[key]
            add(_chunks_at(db, snapshot_id, path, symbol.start_line, symbol.end_line, 2), name)
            incoming = index.incoming.get(key, [])
            callers = [
                e
                for e in incoming
                if e.kind in ("calls", "renders", "references", "inherits") and not is_test_path(e.path)
            ]
            tests = sorted(
                {e.path for e in incoming if e.kind in ("calls", "tests") and is_test_path(e.path)}
            )
            routes = [e.source for e in incoming if e.kind == "handles"]

            steps = path_steps(index, key)
            for step in steps:
                step_path, step_symbol = index.graph.symbols[step.key]
                first = step_symbol.start_line
                add(_chunks_at(db, snapshot_id, step_path, first, first, 1), name)

            where = f"{path}:{symbol.start_line}-{symbol.end_line}"
            fact = f"`{symbol.qualname}` ({symbol.kind}) is defined at {where}."
            if steps:
                listed = ", ".join(
                    f"{_label(index, s.key)} via {s.evidence.kind} at {s.evidence.path}:{s.evidence.line}"
                    for s in steps
                    if s.evidence is not None
                )
                fact += f" Its call path continues to: {listed}."
            if callers:
                listed = ", ".join(
                    f"{_label(index, e.source).split(' (')[0]} ({e.path}:{e.line}, {e.kind}, {e.confidence})"
                    for e in callers[:MAX_LISTED]
                )
                more = f" and {len(callers) - MAX_LISTED} more" if len(callers) > MAX_LISTED else ""
                fact += f" Used by: {listed}{more}."
            else:
                fact += " Nothing else in the repository calls or references it (static analysis)."
            for route_key in routes:
                route = index.graph.routes.get(route_key)
                if route:
                    fact += f" It handles {route.method} {route.path} ({route.file}:{route.line})."
            if tests:
                fact += f" Tests that call it: {', '.join(tests[:4])}."
            else:
                fact += " No test calls it directly."
            out.facts.append(fact)

            for edge in callers[:MAX_CALL_SITES]:
                add(_chunks_at(db, snapshot_id, edge.path, edge.line, edge.line, 1), name)
    return out


def merge(
    graph_chunks: list[RetrievedChunk],
    found: list[RetrievedChunk],
    limit: int,
    budget: int,
    count: Callable[[str], int],
) -> list[RetrievedChunk]:
    """The excerpts an answer sees: graph chunks first (they are about the definitions the question
    names), using at most GRAPH_SHARE of the token budget, then search results that do not repeat
    or overlap them, while the budget lasts; at most `limit` in all. The first excerpt is always
    kept, however long."""

    def covered(chunk: RetrievedChunk) -> bool:
        return any(
            g.chunk_id == chunk.chunk_id
            or (g.path == chunk.path and g.start_line <= chunk.end_line and chunk.start_line <= g.end_line)
            for g in graph_chunks
        )

    merged: list[RetrievedChunk] = []
    used = 0
    graph_budget = int(budget * GRAPH_SHARE) if found else budget
    for chunk in graph_chunks[:limit]:
        cost = count(chunk.text)
        if merged and used + cost > graph_budget:
            continue
        merged.append(chunk)
        used += cost
    for chunk in found:
        if len(merged) >= limit:
            break
        if covered(chunk):
            continue
        cost = count(chunk.text)
        if merged and used + cost > budget:
            continue
        merged.append(chunk)
        used += cost
    return merged
