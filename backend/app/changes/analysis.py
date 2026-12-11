"""What a change does to the code graph.

The repository outside the change comes from an indexed snapshot. Two graphs are built from it:
*before*, with the changed files at their base version, and *after*, with them at their head
version. Changed lines are attributed to the innermost definition containing them. The graph
queries then answer what depends on each changed definition, which routes and frontend code
reach it, and which tests do. Risks are deterministic rules over those results, and each one
carries the evidence it rests on. Nothing here calls a language model.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Literal

from app.analysis.facts import FileFacts, Symbol
from app.analysis.graph import UnmatchedRequest, build_graph, file_key, is_test_path, sym_key
from app.analysis.queries import (
    TOOLING_DIR,
    CoveringTest,
    Evidence,
    GraphIndex,
    ImpactNode,
    impact,
    node_path,
    reached_by_tests,
)
from app.changes.diff import LineChanges
from app.ingestion.languages import detect_language

ChangeKind = Literal["added", "modified", "removed"]
FileStatus = Literal["added", "modified", "removed", "renamed"]
RiskLevel = Literal["high", "medium", "low"]
RouteChangeKind = Literal["added", "removed", "handler_changed", "reaches_changed"]
Analyzer = Callable[[str, str, str], FileFacts | None]

LEVELS: tuple[RiskLevel, ...] = ("high", "medium", "low")
CONFIG_NAMES = ("tsconfig.json", "jsconfig.json")
MANIFEST = re.compile(
    r"(^|/)(package\.json|requirements[\w.-]*\.txt|pyproject\.toml|setup\.py|setup\.cfg|Pipfile|"
    r"poetry\.lock|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|uv\.lock)$"
)
# A heuristic, not a calibrated threshold: a definition this many dependents away from a change
# is worth a reviewer's attention even when tests reach it.
WIDE_IMPACT = 15
UNTESTABLE_KINDS = frozenset({"type", "variable"})  # types and data: nothing to execute
MAX_DEPENDENTS = 200


@dataclass(frozen=True)
class FileChange:
    path: str
    status: FileStatus
    previous_path: str | None = None  # renamed files
    base_content: str | None = None
    head_content: str | None = None
    lines: LineChanges | None = None  # None: no patch (too large or binary), compare definitions
    additions: int = 0
    deletions: int = 0

    @property
    def base_path(self) -> str:
        return self.previous_path or self.path


@dataclass
class ChangedSymbol:
    key: str  # in the after graph; in the before graph for removed definitions
    path: str
    qualname: str
    kind: str
    change: ChangeKind
    line: int
    end_line: int
    lines_changed: int
    signature_before: str | None
    signature_after: str | None
    test: bool
    dependents: list[ImpactNode] = field(default_factory=list)
    routes: list[ImpactNode] = field(default_factory=list)
    frontend_callers: list[ImpactNode] = field(default_factory=list)
    tests: list[CoveringTest] = field(default_factory=list)
    covered: bool = False  # some test reaches it (directly or through callers, routes, imports)
    # Direct dependents in files this change does not touch, for removed definitions and changed
    # signatures: code that may need updating but was not updated here.
    stale_callers: list[ImpactNode] = field(default_factory=list)
    stale_tests: list[CoveringTest] = field(default_factory=list)

    @property
    def signature_changed(self) -> bool:
        before, after = self.signature_before, self.signature_after
        return bool(before and after and " ".join(before.split()) != " ".join(after.split()))


@dataclass(frozen=True)
class RouteChange:
    key: str
    method: str
    path: str
    file: str
    line: int
    change: RouteChangeKind
    via: str | None  # the changed definition that reaches it (handler_changed / reaches_changed)
    callers: tuple[ImpactNode, ...] = ()  # frontend code requesting it (removed routes: still requesting)


@dataclass(frozen=True)
class Risk:
    level: RiskLevel
    kind: str
    message: str
    nodes: tuple[str, ...] = ()
    evidence: tuple[Evidence, ...] = ()


@dataclass
class ChangeReport:
    files: list[FileChange]
    symbols: list[ChangedSymbol]
    module_lines: dict[str, int]  # changed lines outside any definition, per file
    routes: list[RouteChange]
    frontend_callers: list[ImpactNode]
    dependents: list[ImpactNode]  # of all changed definitions, excluding the changed ones
    tests_changed: list[str]
    untested: list[str]  # keys of changed code (not tests, types or migrations) no test reaches
    new_env: list[tuple[str, Evidence]]
    new_unmatched_requests: list[UnmatchedRequest]
    risks: list[Risk]
    before: GraphIndex
    after: GraphIndex
    analyzed_files: set[str] = field(default_factory=set)  # changed files whose language is analysed
    # Every analysed file's facts before and after the change (the snapshot, with changed files at
    # base or head): the review reads raw imports from them, e.g. of stylesheets the graph omits.
    base_facts: dict[str, FileFacts] = field(default_factory=dict)
    head_facts: dict[str, FileFacts] = field(default_factory=dict)

    @property
    def level(self) -> RiskLevel | None:
        found = {r.level for r in self.risks}
        return next((lvl for lvl in LEVELS if lvl in found), None)


def _facts(path: str, content: str | None, analyze: Analyzer) -> FileFacts | None:
    language = detect_language(path)
    if content is None or language is None:
        return None
    return analyze(path, language, content)


def _innermost(symbols: list[Symbol], line: int) -> Symbol | None:
    containing = [s for s in symbols if s.start_line <= line <= s.end_line]
    return min(containing, key=lambda s: s.end_line - s.start_line, default=None)


def _attribute(symbols: list[Symbol], lines: Iterable[int]) -> tuple[Counter[str], int]:
    """Changed lines per innermost definition, and the number outside every definition."""
    counts: Counter[str] = Counter()
    outside = 0
    for line in lines:
        symbol = _innermost(symbols, line)
        if symbol is None:
            outside += 1
        else:
            counts[symbol.qualname] += 1
    return counts, outside


def _own_lines(symbol: Symbol, symbols: list[Symbol], text: list[str]) -> list[str]:
    """The definition's lines without those of definitions nested in it."""
    nested = [
        s
        for s in symbols
        if s is not symbol and symbol.start_line <= s.start_line and s.end_line <= symbol.end_line
    ]
    return [
        text[i - 1].rstrip()
        for i in range(symbol.start_line, min(symbol.end_line, len(text)) + 1)
        if not any(s.start_line <= i <= s.end_line for s in nested)
    ]


def _compare(
    old: dict[str, Symbol], new: dict[str, Symbol], old_text: str, new_text: str
) -> tuple[Counter[str], Counter[str]]:
    """Without a patch: definitions whose own text differs, and those only on one side."""
    old_lines, new_lines = old_text.splitlines(), new_text.splitlines()
    before: Counter[str] = Counter()
    after: Counter[str] = Counter()
    for name in old.keys() | new.keys():
        if name not in new:
            before[name] = old[name].end_line - old[name].start_line + 1
        elif name not in old:
            after[name] = new[name].end_line - new[name].start_line + 1
        else:
            a = _own_lines(old[name], list(old.values()), old_lines)
            b = _own_lines(new[name], list(new.values()), new_lines)
            differing = sum(1 for x, y in zip_longest(a, b) if x != y)
            if differing:
                after[name] = differing
    return before, after


def _direct_untouched(
    nodes: Iterable[ImpactNode], touched: set[str], kinds: set[str] | None = None
) -> list[ImpactNode]:
    return [
        n
        for n in nodes
        if n.depth == 1 and node_path(n.key) not in touched and (kinds is None or n.evidence.kind in kinds)
    ]


def analyze_change(
    snapshot_facts: dict[str, FileFacts],
    configs: dict[str, str],
    changes: list[FileChange],
    analyze: Analyzer,
) -> ChangeReport:
    base_facts, head_facts = dict(snapshot_facts), dict(snapshot_facts)
    base_configs, head_configs = dict(configs), dict(configs)
    before: dict[str, FileFacts] = {}
    after: dict[str, FileFacts] = {}
    for c in changes:
        for facts, cfg in ((base_facts, base_configs), (head_facts, head_configs)):
            facts.pop(c.path, None)
            facts.pop(c.base_path, None)
            cfg.pop(c.path, None)
            cfg.pop(c.base_path, None)
        if c.status != "added":
            if (found := _facts(c.base_path, c.base_content, analyze)) is not None:
                base_facts[c.base_path] = before[c.base_path] = found
            if c.base_path.rsplit("/", 1)[-1] in CONFIG_NAMES and c.base_content is not None:
                base_configs[c.base_path] = c.base_content
        if c.status != "removed":
            if (found := _facts(c.path, c.head_content, analyze)) is not None:
                head_facts[c.path] = after[c.path] = found
            if c.path.rsplit("/", 1)[-1] in CONFIG_NAMES and c.head_content is not None:
                head_configs[c.path] = c.head_content

    base = GraphIndex(build_graph(base_facts, base_configs))
    head = GraphIndex(build_graph(head_facts, head_configs))
    touched = {c.path for c in changes} | {c.base_path for c in changes}
    reached = reached_by_tests(head)

    symbols: list[ChangedSymbol] = []
    module_lines: dict[str, int] = {}
    for c in changes:
        old = {s.qualname: s for s in before[c.base_path].symbols} if c.base_path in before else {}
        new = {s.qualname: s for s in after[c.path].symbols} if c.path in after else {}
        if not old and not new:
            continue
        if c.lines is not None:
            removed, outside_old = _attribute(list(old.values()), c.lines.removed)
            added, outside_new = _attribute(list(new.values()), c.lines.added)
            if outside_old + outside_new:
                module_lines[c.path] = outside_old + outside_new
        else:
            removed, added = _compare(old, new, c.base_content or "", c.head_content or "")
        for name in sorted(removed.keys() | added.keys(), key=lambda n: (new.get(n) or old[n]).start_line):
            symbols.append(_changed(c, name, old.get(name), new.get(name), removed[name] + added[name]))

    changed_keys = {s.key for s in symbols}
    for s in symbols:
        index = base if s.change == "removed" else head
        if s.key not in index.graph.symbols:
            continue
        result = impact(index, s.key)
        s.dependents, s.routes, s.tests = result.dependents, result.routes, result.tests
        s.frontend_callers = result.frontend_callers
        s.covered = bool(result.tests) or s.key in reached
        if s.change == "removed":
            s.stale_callers = _direct_untouched(result.dependents, touched)
            s.stale_tests = [t for t in result.tests if t.direct and t.test_file not in touched]
        elif s.signature_changed:
            s.stale_callers = _direct_untouched(result.dependents, touched, {"calls", "renders"})

    report = ChangeReport(
        files=changes,
        symbols=symbols,
        module_lines=module_lines,
        routes=_route_changes(base, head, symbols, touched),
        frontend_callers=_union(
            n for s in symbols if not s.test and s.change != "removed" for n in s.frontend_callers
        ),
        dependents=_union(
            n for s in symbols if not s.test for n in s.dependents if n.key not in changed_keys
        )[:MAX_DEPENDENTS],
        tests_changed=sorted(c.path for c in changes if is_test_path(c.path)),
        untested=[s.key for s in _untested(symbols)],
        new_env=_new_env(base, head),
        new_unmatched_requests=_new_unmatched(base, head),
        risks=[],
        before=base,
        after=head,
        analyzed_files=set(before) | set(after),
        base_facts=base_facts,
        head_facts=head_facts,
    )
    report.risks = _risks(report, base, touched)
    return report


def _changed(c: FileChange, name: str, old: Symbol | None, new: Symbol | None, lines: int) -> ChangedSymbol:
    change: ChangeKind = "removed" if new is None else "added" if old is None else "modified"
    symbol = new or old
    assert symbol is not None
    path = c.base_path if new is None else c.path
    return ChangedSymbol(
        key=sym_key(path, name),
        path=path,
        qualname=name,
        kind=symbol.kind,
        change=change,
        line=symbol.start_line,
        end_line=symbol.end_line,
        lines_changed=lines,
        signature_before=old.signature if old else None,
        signature_after=new.signature if new else None,
        test=is_test_path(path),
    )


def _union(nodes: Iterable[ImpactNode]) -> list[ImpactNode]:
    best: dict[str, ImpactNode] = {}
    for n in nodes:
        if n.key not in best or n.depth < best[n.key].depth:
            best[n.key] = n
    return sorted(best.values(), key=lambda n: (n.depth, n.key))


def _route_changes(
    base: GraphIndex, head: GraphIndex, symbols: list[ChangedSymbol], touched: set[str]
) -> list[RouteChange]:
    out: dict[str, RouteChange] = {}
    before, after = base.graph.routes, head.graph.routes
    for key in after.keys() - before.keys():
        r = after[key]
        out[key] = RouteChange(key, r.method, r.path, r.file, r.line, "added", r.handler)
    for key in before.keys() - after.keys():
        r = before[key]
        still = [
            ImpactNode(e.source, 1, e.confidence, key, Evidence(e.path, e.line, e.kind, e.detail))
            for e in base.incoming.get(key, [])
            if e.kind == "http_request" and not is_test_path(e.path) and e.path not in touched
        ]
        out[key] = RouteChange(key, r.method, r.path, r.file, r.line, "removed", r.handler, tuple(still))
    changed = {s.key for s in symbols if s.change != "removed"}
    for s in symbols:
        if s.change == "removed" or s.test:
            continue
        for node in s.routes:
            if node.key in out or node.key not in after:
                continue
            r = after[node.key]
            kind: RouteChangeKind = "handler_changed" if r.handler in changed else "reaches_changed"
            out[node.key] = RouteChange(node.key, r.method, r.path, r.file, r.line, kind, s.key)
    order = {"removed": 0, "added": 1, "handler_changed": 2, "reaches_changed": 3}
    # Routes declared in test code (fixture apps) are test data, not the application's API.
    routes = [r for r in out.values() if not is_test_path(r.file)]
    return sorted(routes, key=lambda r: (order[r.change], r.path, r.method))


def _new_env(base: GraphIndex, head: GraphIndex) -> list[tuple[str, Evidence]]:
    known = {e.target for e in base.graph.edges if e.kind == "reads_env"}
    found: dict[str, Evidence] = {}
    for e in head.graph.edges:
        if (
            e.kind == "reads_env"
            and e.target not in known
            and e.target not in found
            and not is_test_path(e.path)
        ):
            found[e.target] = Evidence(e.path, e.line, e.kind, e.detail)
    return sorted(((k[4:], v) for k, v in found.items()), key=lambda kv: kv[0])


def _new_unmatched(base: GraphIndex, head: GraphIndex) -> list[UnmatchedRequest]:
    known = {(u.method, u.url, u.path) for u in base.graph.unmatched_requests}
    return [
        u
        for u in head.graph.unmatched_requests
        if (u.method, u.url, u.path) not in known and not is_test_path(u.path)
    ]


def _untested(symbols: list[ChangedSymbol]) -> list[ChangedSymbol]:
    return [
        s
        for s in symbols
        if not s.test
        and s.change != "removed"
        and not s.covered
        and s.kind not in UNTESTABLE_KINDS
        and not TOOLING_DIR.search(s.path)
    ]


def _names(keys: Iterable[str]) -> str:
    names = [k.split("#", 1)[-1] if k.startswith("sym:") else k.split(":", 1)[-1] for k in keys]
    shown = ", ".join(f"`{n}`" for n in names[:5])
    return shown + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def _risks(report: ChangeReport, base: GraphIndex, touched: set[str]) -> list[Risk]:
    risks: list[Risk] = []
    code = [s for s in report.symbols if not s.test]

    for s in code:
        if s.change == "removed" and (s.stale_callers or s.stale_tests):
            users = [n.key for n in s.stale_callers] + [f"file:{t.test_file}" for t in s.stale_tests]
            risks.append(
                Risk(
                    "high",
                    "removed_still_used",
                    f"`{s.qualname}` is removed, but {len(users)} place(s) in files this change does not "
                    f"touch still use it: {_names(users)}.",
                    (s.key, *users),
                    tuple(n.evidence for n in s.stale_callers) + tuple(t.evidence for t in s.stale_tests),
                )
            )
    for c in report.files:
        if c.status != "renamed" or c.previous_path is None:
            continue
        importers = [
            e
            for e in base.incoming.get(file_key(c.previous_path), [])
            if e.kind == "imports" and e.path not in touched
        ]
        if importers:
            risks.append(
                Risk(
                    "high",
                    "moved_file_still_imported",
                    f"`{c.previous_path}` moved to `{c.path}`, but {len(importers)} file(s) this change "
                    "does not "
                    f"touch still import the old path: {_names(file_key(e.path) for e in importers)}.",
                    tuple(file_key(e.path) for e in importers),
                    tuple(Evidence(e.path, e.line, e.kind, e.detail) for e in importers),
                )
            )
    for r in report.routes:
        if r.change == "removed" and r.callers:
            risks.append(
                Risk(
                    "high",
                    "removed_route_still_requested",
                    f"`{r.method} {r.path}` is removed, but frontend code this change does not touch still "
                    f"requests it: {_names(n.key for n in r.callers)}.",
                    (r.key, *(n.key for n in r.callers)),
                    tuple(n.evidence for n in r.callers),
                )
            )
    if report.new_unmatched_requests:
        reqs = report.new_unmatched_requests
        risks.append(
            Risk(
                "high",
                "request_to_missing_route",
                f"{len(reqs)} request(s) added or changed here match no route in the repository: "
                + ", ".join(f"`{u.method} {u.url}`" for u in reqs[:5])
                + ".",
                tuple(u.caller for u in reqs),
                tuple(Evidence(u.path, u.line, "http_request", f"{u.method} {u.url}") for u in reqs),
            )
        )

    for s in code:
        if s.change == "modified" and s.signature_changed and s.stale_callers:
            risks.append(
                Risk(
                    "medium",
                    "signature_changed",
                    f"The signature of `{s.qualname}` changed and {len(s.stale_callers)} caller(s) in files "
                    f"this change does not touch were not updated: {_names(n.key for n in s.stale_callers)}. "
                    "Check "
                    "they still match.",
                    (s.key, *(n.key for n in s.stale_callers)),
                    tuple(n.evidence for n in s.stale_callers),
                )
            )

    untested = _untested(code)
    reachable = [s for s in untested if s.dependents or s.routes]
    isolated = [s for s in untested if not (s.dependents or s.routes)]
    if reachable:
        risks.append(
            Risk(
                "medium",
                "untested_change",
                f"{len(reachable)} changed definition(s) that other code or an API route depends on are not "
                f"reached by any test: {_names(s.key for s in reachable)}.",
                tuple(s.key for s in reachable),
                tuple(Evidence(s.path, s.line, "definition") for s in reachable),
            )
        )
    if isolated:
        risks.append(
            Risk(
                "low",
                "untested_change",
                f"{len(isolated)} changed definition(s) are not reached by any test: "
                f"{_names(s.key for s in isolated)}.",
                tuple(s.key for s in isolated),
                tuple(Evidence(s.path, s.line, "definition") for s in isolated),
            )
        )

    wide = [s for s in code if s.change != "removed" and len(s.dependents) >= WIDE_IMPACT]
    if wide:
        risks.append(
            Risk(
                "medium",
                "wide_impact",
                f"{len(wide)} changed definition(s) have {WIDE_IMPACT} or more dependents: "
                + ", ".join(f"`{s.qualname}` ({len(s.dependents)})" for s in wide[:5])
                + ".",
                tuple(s.key for s in wide),
                tuple(Evidence(s.path, s.line, "definition") for s in wide),
            )
        )

    migrations = [c.path for c in report.files if TOOLING_DIR.search(c.path)]
    if migrations:
        risks.append(
            Risk(
                "medium",
                "migration",
                f"{len(migrations)} database migration file(s) changed. Check they run forwards and "
                "backwards on existing data.",
                tuple(file_key(p) for p in migrations),
                tuple(Evidence(p, 1, "changed") for p in migrations),
            )
        )
    if report.new_env:
        risks.append(
            Risk(
                "low",
                "new_configuration",
                "New environment variables are read: "
                + ", ".join(f"`{name}`" for name, _ in report.new_env)
                + ". Every deployment needs them set.",
                tuple(f"env:{name}" for name, _ in report.new_env),
                tuple(ev for _, ev in report.new_env),
            )
        )
    manifests = [c.path for c in report.files if MANIFEST.search(c.path) and not is_test_path(c.path)]
    if manifests:
        risks.append(
            Risk(
                "low",
                "dependencies_changed",
                f"Dependency files changed: {', '.join(f'`{p}`' for p in manifests)}.",
                tuple(file_key(p) for p in manifests),
                tuple(Evidence(p, 1, "changed") for p in manifests),
            )
        )
    unparsed = sorted(p for p in report.after.graph.parse_errors if p in touched)
    if unparsed:
        risks.append(
            Risk(
                "low",
                "not_analysed",
                f"{len(unparsed)} changed file(s) could not be parsed, so this report is incomplete "
                "for them.",
                tuple(file_key(p) for p in unparsed),
                tuple(Evidence(p, 1, "parse_error") for p in unparsed),
            )
        )
    order = {lvl: i for i, lvl in enumerate(LEVELS)}
    return sorted(risks, key=lambda r: order[r.level])
