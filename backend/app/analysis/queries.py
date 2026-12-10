"""Questions answered from the code graph: change impact, flow traces and assessments.

Every result points at evidence (the path and line of the edge that links it) and carries the
confidence of the weakest link that led to it: "confirmed" when every step was resolved by the
language's rules, "inferred" when any step was a URL match or a unique-name guess.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from app.analysis.graph import CodeGraph, Confidence, Edge, file_key, is_test_path

# `source` depends on `target`: changing the target can break the source.
DEPENDENCY_KINDS = frozenset({"calls", "references", "renders", "inherits", "uses_model"})
# What a trace follows forward from a starting point.
TRACE_KINDS = frozenset(
    {"calls", "renders", "uses_model", "http_request", "handles", "external_call", "reads_env", "contains"}
)
# Run by tooling by convention (migration upgrade/downgrade), never called from the code.
TOOLING_DIR = re.compile(r"(^|/)(migrations|alembic)/")
# How a test reaches code: what it calls, nested definitions of what it calls, and what that calls.
REACH_KINDS = frozenset({"calls", "renders", "uses_model", "contains"})
MODULE_REACH_KINDS = frozenset({"imports", "calls"})  # module-level calls run on import
MAX_IMPACT_DEPTH = 3
MAX_RESULTS = 200
MAX_TRACE_NODES = 120


def _weaker(a: Confidence, b: Confidence) -> Confidence:
    return "inferred" if "inferred" in (a, b) else "confirmed"


def node_path(key: str) -> str | None:
    """The file a node lives in (None for routes, packages and environment variables)."""
    if key.startswith("file:"):
        return key[5:]
    if key.startswith("sym:"):
        return key[4:].split("#", 1)[0]
    return None


class GraphIndex:
    """Adjacency lists over a CodeGraph, built once per snapshot."""

    def __init__(self, graph: CodeGraph) -> None:
        self.graph = graph
        self.incoming: dict[str, list[Edge]] = defaultdict(list)
        self.outgoing: dict[str, list[Edge]] = defaultdict(list)
        self.children: dict[str, list[str]] = defaultdict(list)
        self.file_symbols: dict[str, list[str]] = defaultdict(list)
        for edge in graph.edges:
            self.incoming[edge.target].append(edge)
            self.outgoing[edge.source].append(edge)
            if edge.kind == "contains":
                self.children[edge.source].append(edge.target)
        for key, (path, _symbol) in graph.symbols.items():
            self.file_symbols[path].append(key)

    def exists(self, key: str) -> bool:
        return (
            key in self.graph.symbols
            or key in self.graph.routes
            or (key.startswith("file:") and key[5:] in self.graph.files)
        )

    def descendants(self, key: str) -> list[str]:
        out, stack = [], [key]
        while stack:
            for child in self.children.get(stack.pop(), []):
                out.append(child)
                stack.append(child)
        return out

    def location(self, key: str) -> tuple[str | None, int | None]:
        if key in self.graph.symbols:
            path, symbol = self.graph.symbols[key]
            return path, symbol.start_line
        if key in self.graph.routes:
            route = self.graph.routes[key]
            return route.file, route.line
        return node_path(key), None


# ─── Change impact ───


@dataclass(frozen=True)
class Evidence:
    path: str
    line: int
    kind: str
    detail: str | None = None


@dataclass(frozen=True)
class ImpactNode:
    key: str
    depth: int  # 1 = depends on the target directly
    confidence: Confidence
    via: str  # the node it depends on (the target or a node one step closer to it)
    evidence: Evidence


@dataclass(frozen=True)
class CoveringTest:
    test_file: str
    covers: str  # the impacted definition the test calls, or the route it requests
    direct: bool  # covers the target itself
    evidence: Evidence
    confidence: Confidence = "confirmed"  # inferred: the test requests a route matched by URL


@dataclass
class Impact:
    target: str
    seeds: list[str]  # the target and everything it contains
    dependents: list[ImpactNode] = field(default_factory=list)
    routes: list[ImpactNode] = field(default_factory=list)
    frontend_callers: list[ImpactNode] = field(default_factory=list)
    tests: list[CoveringTest] = field(default_factory=list)
    untested_dependents: list[str] = field(default_factory=list)
    side_effects: list[Edge] = field(default_factory=list)  # env reads and external calls of the target
    entry_points: list[tuple[str, str, int, str]] = field(default_factory=list)
    truncated: bool = False


def _evidence(edge: Edge) -> Evidence:
    return Evidence(edge.path, edge.line, edge.kind, edge.detail)


def impact(index: GraphIndex, target: str, max_depth: int = MAX_IMPACT_DEPTH) -> Impact:
    """What depends on `target` (a file, a definition or a route), what reaches it from outside, and
    which tests exercise it. Dependents found through test files are reported as tests, not
    dependents. For a route, its callers and the tests that request it are the result."""
    graph = index.graph
    if target.startswith("file:"):
        seeds = [target, *index.file_symbols.get(target[5:], [])]
    else:
        seeds = [target, *index.descendants(target)]
    seed_set = set(seeds)
    result = Impact(target=target, seeds=seeds)

    found: dict[str, ImpactNode] = {}
    frontier: list[tuple[str, Confidence]] = [(s, "confirmed") for s in seeds]
    for depth in range(1, max_depth + 1):
        next_frontier: list[tuple[str, Confidence]] = []
        for node, confidence in frontier:
            for edge in index.incoming.get(node, []):
                kinds = DEPENDENCY_KINDS | ({"imports"} if node.startswith("file:") else set())
                if edge.kind not in kinds:
                    continue
                source = edge.source
                source_path = node_path(source)
                if source in seed_set or source in found or source_path is None or is_test_path(source_path):
                    continue
                if len(found) >= MAX_RESULTS:
                    result.truncated = True
                    break
                item = ImpactNode(source, depth, _weaker(confidence, edge.confidence), node, _evidence(edge))
                found[source] = item
                next_frontier.append((source, item.confidence))
        frontier = next_frontier
        if not frontier:
            break
    result.dependents = sorted(found.values(), key=lambda n: (n.depth, n.key))

    # Routes whose handler is the target or depends on it, and frontend code that requests them.
    affected = seed_set | set(found)
    confidence_of = {k: n.confidence for k, n in found.items()} | {s: "confirmed" for s in seeds}
    routes: dict[str, ImpactNode] = {}
    for key in affected:
        for edge in index.incoming.get(key, []):
            if edge.kind == "handles" and edge.source not in routes:
                routes[edge.source] = ImpactNode(
                    edge.source,
                    0,
                    confidence_of[key],
                    key,
                    _evidence(edge),
                )
    # A route as the target: its own callers and the tests that request it are what changing it
    # (its path, method or contract) affects.
    if target in graph.routes and target not in routes:
        declared = graph.routes[target]
        routes[target] = ImpactNode(
            target, 0, "confirmed", target, Evidence(declared.file, declared.line, "route")
        )
    result.routes = sorted(routes.values(), key=lambda n: n.key)
    callers: dict[str, ImpactNode] = {}
    for route_key, route in routes.items():
        for edge in index.incoming.get(route_key, []):
            if edge.kind == "http_request" and is_test_path(edge.path):
                result.tests.append(
                    CoveringTest(
                        edge.path,
                        route_key,
                        False,
                        _evidence(edge),
                        _weaker(route.confidence, edge.confidence),
                    )
                )
            elif edge.kind == "http_request" and edge.source not in callers:
                callers[edge.source] = ImpactNode(
                    edge.source, 0, _weaker(route.confidence, edge.confidence), route_key, _evidence(edge)
                )
    result.frontend_callers = sorted(callers.values(), key=lambda n: n.key)

    # Tests that call the target or any of its dependents.
    covered: set[str] = set()
    for key in [*seeds, *found]:
        for edge in index.incoming.get(key, []):
            if edge.kind == "tests":
                covered.add(key)
                result.tests.append(CoveringTest(edge.source[5:], key, key in seed_set, _evidence(edge)))
    # One row per test file and what it covers: a test that calls it several times is still one test.
    # Sorted first so a direct or confirmed link is the one kept.
    result.tests.sort(
        key=lambda t: (not t.direct, t.test_file, t.covers, t.confidence != "confirmed", t.evidence.line)
    )
    unique: dict[tuple[str, str], CoveringTest] = {}
    for test in result.tests:
        unique.setdefault((test.test_file, test.covers), test)
    result.tests = list(unique.values())
    reached = reached_by_tests(index)
    result.untested_dependents = sorted(
        n.key
        for n in found.values()
        if n.depth == 1 and n.key.startswith("sym:") and n.key not in covered and n.key not in reached
    )

    result.side_effects = [
        e for s in seeds for e in index.outgoing.get(s, []) if e.kind in ("reads_env", "external_call")
    ]
    touched = {node_path(k) for k in affected}
    result.entry_points = [e for e in graph.entry_points if e[0] in touched]
    return result


# ─── Flow trace ───


@dataclass
class TraceNode:
    key: str
    confidence: Confidence
    evidence: Evidence | None  # the edge that led here (None for the start)
    children: list[TraceNode] = field(default_factory=list)
    repeated: bool = False  # already shown earlier in the trace: not expanded again


def trace(index: GraphIndex, start: str, max_depth: int = 8) -> tuple[TraceNode, bool]:
    """What runs from `start` onwards: calls, requests to the app's own routes, the handlers that
    serve them, models used, external services and environment variables. Returns the tree and
    whether it was cut short."""
    root = TraceNode(start, "confirmed", None)
    seen = {start}
    count = 1
    truncated = False
    frontier = [(root, 0)]
    while frontier:
        node, depth = frontier.pop(0)
        if depth >= max_depth:
            truncated = truncated or any(e.kind in TRACE_KINDS for e in index.outgoing.get(node.key, []))
            continue
        edges = sorted(
            (e for e in index.outgoing.get(node.key, []) if e.kind in TRACE_KINDS),
            key=lambda e: (e.line, e.target),
        )
        targets_done: set[str] = set()
        for edge in edges:
            if edge.target in targets_done:
                continue
            targets_done.add(edge.target)
            if count >= MAX_TRACE_NODES:
                truncated = True
                break
            child = TraceNode(edge.target, _weaker(node.confidence, edge.confidence), _evidence(edge))
            count += 1
            if edge.target in seen:
                child.repeated = True
            else:
                seen.add(edge.target)
                frontier.append((child, depth + 1))
            node.children.append(child)
    return root, truncated


# ─── Assessments ───


FindingKind = Literal["cycle", "unused", "untested", "unmatched_request", "parse_error"]


@dataclass(frozen=True)
class Finding:
    kind: FindingKind
    nodes: tuple[str, ...]
    confidence: Confidence
    message: str
    path: str | None = None
    line: int | None = None


def import_cycles(graph: CodeGraph) -> list[list[str]]:
    """Groups of files that import each other (strongly connected components), test files excluded."""
    adjacency: dict[str, list[str]] = defaultdict(list)
    for e in graph.edges:
        if e.kind == "imports" and not is_test_path(e.path):
            adjacency[e.source].append(e.target)
    index_of: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    cycles: list[list[str]] = []
    counter = 0
    for root in sorted(adjacency):
        if root in index_of:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        while work:  # iterative Tarjan
            node, i = work.pop()
            if i == 0:
                index_of[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            neighbours = adjacency.get(node, [])
            if i < len(neighbours):
                work.append((node, i + 1))
                nxt = neighbours[i]
                if nxt not in index_of:
                    work.append((nxt, 0))
                elif nxt in on_stack:
                    low[node] = min(low[node], index_of[nxt])
                continue
            if low[node] == index_of[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    cycles.append(sorted(component))
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
    return sorted(cycles)


def possibly_unused(index: GraphIndex) -> list[str]:
    """Functions and classes nothing in the repository refers to. Reported as inferred: frameworks
    (decorators, dependency injection, file-based routing) and dynamic access are invisible to
    static analysis, so these are candidates to check, not proof."""
    graph = index.graph
    entry_files = {p for p, *_ in graph.entry_points}
    handlers = {e.target for e in graph.edges if e.kind == "handles"}
    out = []
    for key, (path, symbol) in graph.symbols.items():
        if symbol.kind not in ("function", "class", "model") or symbol.parent:
            continue
        if is_test_path(path) or TOOLING_DIR.search(path) or path in entry_files or key in handlers:
            continue
        if symbol.decorators:  # possibly registered with a framework that calls it
            continue
        name = symbol.name
        if name.startswith("__") or name in ("main", "default"):
            continue
        used = any(
            e.kind in (*DEPENDENCY_KINDS, "tests", "http_request", "handles")
            for e in index.incoming.get(key, [])
        )
        if not used:
            out.append(key)
    return sorted(out)


def reached_by_tests(index: GraphIndex) -> set[str]:
    """Definitions some test reaches: those a test calls, the handlers of routes a test requests
    (matched by URL), code that runs when a test imports a module (module-level calls, through
    the module's own imports), and everything those call, render or contain, transitively."""
    graph = index.graph
    start = [e.target for e in graph.edges if e.kind == "tests"]
    start.extend(file_key(p) for p in graph.files if is_test_path(p))
    for e in graph.edges:
        if e.kind == "http_request" and is_test_path(e.path):
            start.extend(h.target for h in index.outgoing.get(e.target, []) if h.kind == "handles")
    reached: set[str] = set()
    stack = start
    while stack:
        node = stack.pop()
        if node in reached:
            continue
        reached.add(node)
        # From a module: what importing it runs. From a definition: what calling it runs.
        kinds = MODULE_REACH_KINDS if node.startswith("file:") else REACH_KINDS
        stack.extend(e.target for e in index.outgoing.get(node, []) if e.kind in kinds)
    return reached


def untested_with_callers(index: GraphIndex) -> list[str]:
    """Functions and methods other (non-test) code calls that no test reaches (see reached_by_tests)."""
    graph = index.graph
    reached = reached_by_tests(index)
    out = []
    for key, (path, symbol) in graph.symbols.items():
        if is_test_path(path) or TOOLING_DIR.search(path) or symbol.kind not in ("function", "method"):
            continue
        if key in reached:
            continue
        if any(e.kind == "calls" and not is_test_path(e.path) for e in index.incoming.get(key, [])):
            out.append(key)
    return sorted(out)


def assess(index: GraphIndex) -> list[Finding]:
    graph = index.graph
    findings: list[Finding] = []
    for cycle in import_cycles(graph):
        names = " → ".join(c[5:] for c in cycle)
        findings.append(
            Finding("cycle", tuple(cycle), "confirmed", f"These files import each other: {names}")
        )
    for key in untested_with_callers(index):
        path, line = index.location(key)
        findings.append(
            Finding(
                "untested", (key,), "confirmed", "Called by other code, but no test reaches it", path, line
            )
        )
    for key in possibly_unused(index):
        path, line = index.location(key)
        findings.append(
            Finding("unused", (key,), "inferred", "Nothing in the repository refers to it", path, line)
        )
    for u in graph.unmatched_requests:
        findings.append(
            Finding(
                "unmatched_request",
                (u.caller,),
                "inferred",
                f"{u.method} {u.url} matches no route defined in the repository",
                u.path,
                u.line,
            )
        )
    for path, error in sorted(graph.parse_errors.items()):
        findings.append(
            Finding("parse_error", (file_key(path),), "confirmed", f"Could not be parsed: {error}", path)
        )
    return findings


def find_nodes(index: GraphIndex, query: str, limit: int = 20) -> list[str]:
    """Definitions, API routes and files whose name matches `query` (case-insensitive), best
    matches first. A route matches by method and path ("POST /api/farmers") or path alone."""
    q = query.strip().lower()
    if not q:
        return []
    scored: list[tuple[int, str]] = []
    for key, (path, symbol) in index.graph.symbols.items():
        name, qual = symbol.name.lower(), symbol.qualname.lower()
        if q in (name, qual):
            scored.append((0, key))
        elif name.startswith(q) or qual.startswith(q):
            scored.append((1, key))
        elif q in qual or q in path.lower():
            scored.append((3, key))
    for key, route in index.graph.routes.items():
        label, path = f"{route.method} {route.path}".lower(), route.path.lower()
        if q in (label, path):
            scored.append((0, key))
        elif q in label:
            scored.append((2, key))
    for path in index.graph.files:
        base = path.rsplit("/", 1)[-1].lower()
        if q == base or base.split(".")[0] == q:
            scored.append((0, file_key(path)))
        elif q in path.lower():
            scored.append((2, file_key(path)))
    scored.sort(key=lambda s: (s[0], len(s[1]), s[1]))
    return [k for _, k in scored[:limit]]


def iter_keys(nodes: Iterable[ImpactNode]) -> list[str]:
    return [n.key for n in nodes]
