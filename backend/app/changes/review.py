"""What a reviewer needs from a change analysis, on top of the graph facts in analysis.py.

- Moved and deleted files that code imports by path (stylesheets, images, JSON, and code): who
  still imports the old path, and who was updated. Confirmed safe moves are reported too.
- Freshness: how old the pull request is and how far its base branch has moved since.
- Tests: whether the repository has any. Without tests, one statement replaces a list of
  "untested" findings that would otherwise flag every change.
- What to verify: a checklist from the graph (screens and routes that reach the change, moved
  files, changed signatures, migrations, configuration).
- A verdict: the headline, the reasons, and the checks that passed.

Everything is deterministic and cites where it comes from. Nothing here calls a language model.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.analysis.extract import ANALYZED_LANGUAGES
from app.analysis.facts import FileFacts
from app.analysis.graph import is_test_path
from app.analysis.queries import TOOLING_DIR, Evidence, node_path
from app.changes.analysis import ChangedSymbol, ChangeReport, Risk, RiskLevel
from app.ingestion.languages import detect_language

# A pull request this many commits behind its base branch, or this old, is reviewed against code
# that may have changed under it. Heuristics, not calibrated thresholds.
STALE_COMMITS = 20
STALE_DAYS = 90
SCREEN_DIR = re.compile(r"(^|/)(pages|views|screens|routes|app)/", re.IGNORECASE)
COMPONENT_FILE = re.compile(r"\.(jsx|tsx)$")
MAX_CHECKLIST = 8


@dataclass(frozen=True)
class ImportSite:
    path: str
    line: int
    specifier: str


@dataclass
class FileMove:
    old_path: str
    new_path: str | None  # None: deleted
    analysed: bool  # code the graph understands; otherwise a stylesheet, image, data...
    still_importing: list[ImportSite] = field(default_factory=list)  # at head, the old path
    updated: list[ImportSite] = field(default_factory=list)  # at head, the new path, imported before

    @property
    def broken(self) -> bool:
        return bool(self.still_importing)


@dataclass(frozen=True)
class Freshness:
    state: str | None  # open | closed | merged; None for a commit range
    created_at: datetime | None
    base_ref: str | None
    commits_behind: int | None  # commits on the base branch the change does not have

    def age_days(self, now: datetime | None = None) -> int | None:
        if self.created_at is None:
            return None
        return ((now or datetime.now(UTC)) - self.created_at).days

    def stale(self, now: datetime | None = None) -> bool:
        age = self.age_days(now)
        return self.state in (None, "open") and (
            (self.commits_behind or 0) >= STALE_COMMITS or (age is not None and age >= STALE_DAYS)
        )


@dataclass(frozen=True)
class CheckItem:
    text: str
    evidence: Evidence | None = None


@dataclass
class Review:
    headline: str
    level: RiskLevel | None
    reasons: list[str]
    confirmed: list[str]  # checks that ran and found nothing wrong
    checklist: list[CheckItem]
    moves: list[FileMove]
    freshness: Freshness
    test_files: int  # in the repository (the indexed snapshot)
    app_shell: list[str]  # dependents that are the application's shell (entry files): hidden by default
    risks: list[Risk]


def _resolves(specifier: str, importer: str, target: str) -> bool:
    """A relative import from `importer` names `target` (with or without its extension or /index)."""
    if not specifier.startswith("."):
        return False
    candidate = posixpath.normpath(posixpath.join(posixpath.dirname(importer), specifier))
    if candidate == target:
        return True
    # Only code is imported without its extension (or as a folder's index); a stylesheet or image
    # must be named exactly, or `./pages/Vendors` (the component) would match Vendors.css.
    if detect_language(target) not in ANALYZED_LANGUAGES:
        return False
    stem = target.rsplit(".", 1)[0]
    return candidate == stem or (stem.endswith("/index") and candidate == stem[: -len("/index")])


def _importers(facts: dict[str, FileFacts], target: str) -> list[ImportSite]:
    return [
        ImportSite(path, imp.line, imp.module)
        for path, f in sorted(facts.items())
        for imp in f.imports
        if _resolves(imp.module, path, target)
    ]


def file_moves(report: ChangeReport) -> list[FileMove]:
    moves: list[FileMove] = []
    for c in report.files:
        if c.status not in ("renamed", "removed"):
            continue
        old = c.base_path
        new = c.path if c.status == "renamed" else None
        before = _importers(report.base_facts, old)
        still = _importers(report.head_facts, old)
        updated = []
        if new is not None:
            importers_before = {site.path for site in before}
            updated = [s for s in _importers(report.head_facts, new) if s.path in importers_before]
        moves.append(FileMove(old, new, detect_language(old) in ANALYZED_LANGUAGES, still, updated))
    return moves


def _move_risks(moves: list[FileMove], report: ChangeReport) -> list[Risk]:
    """Broken imports of moved or deleted files the graph does not cover (stylesheets, data...),
    and of code still imported by files this change touched (the graph rule covers untouched ones)."""
    already = {e.path for r in report.risks if r.kind == "moved_file_still_imported" for e in r.evidence}
    risks: list[Risk] = []
    for m in moves:
        sites = [s for s in m.still_importing if not (m.analysed and s.path in already)]
        if not sites:
            continue
        what = f"moved to `{m.new_path}`" if m.new_path else "deleted"
        risks.append(
            Risk(
                "high",
                "moved_file_still_imported" if m.new_path else "deleted_file_still_imported",
                f"`{m.old_path}` is {what}, but {len(sites)} file(s) still import the old path: "
                + ", ".join(f"`{s.path}`" for s in sites[:5])
                + ". The build or that screen will fail to load it.",
                tuple(f"file:{s.path}" for s in sites),
                tuple(Evidence(s.path, s.line, "imports", s.specifier) for s in sites),
            )
        )
    return risks


def _first_sentence(text: str) -> str:
    match = re.match(r"(.+?[.!?])(\s|$)", text)
    return match.group(1) if match else text


def _component(s: ChangedSymbol) -> tuple[str, str]:
    """The component a change is in: `Confirmation.handleFormSubmit` is inside `Confirmation`."""
    top = s.qualname.split(".", 1)[0]
    return top, f"sym:{s.path}#{top}"


def _shown_by(report: ChangeReport, s: ChangedSymbol, key: str) -> tuple[str, str]:
    """Where a changed component appears: ("screen", path) for itself or the nearest dependent in a
    pages-like folder, else ("parent", path) for the file that renders it (React Router's App),
    else ("unknown", its own path)."""
    if SCREEN_DIR.search(s.path):
        return "screen", s.path
    pages = sorted((n.depth, p) for n in s.dependents if SCREEN_DIR.search(p := node_path(n.key) or ""))
    if pages:
        return "screen", pages[0][1]
    parents = sorted(
        {e.path for e in report.after.incoming.get(key, []) if e.kind == "renders" and e.path != s.path}
    )
    return ("parent", parents[0]) if parents else ("unknown", s.path)


def _name(path: str) -> str:
    return path.rsplit("/", 1)[-1].rsplit(".", 1)[0]


def checklist(report: ChangeReport, moves: list[FileMove], has_tests: bool) -> list[CheckItem]:
    items: list[CheckItem] = []
    code = [s for s in report.symbols if not s.test and s.change != "removed"]

    # Screens: group changed components by the page (or the file) they appear on.
    groups: dict[tuple[str, str], dict[str, ChangedSymbol]] = {}
    for s in code:
        if not COMPONENT_FILE.search(s.path) or not s.qualname[:1].isupper():
            continue
        name, key = _component(s)
        groups.setdefault(_shown_by(report, s, key), {}).setdefault(name, s)
    for (how, where), parts in sorted(
        groups.items(), key=lambda g: ("screen", "parent", "unknown").index(g[0][0])
    ):
        names = ", ".join(f"`{n}`" for n in list(parts)[:4]) + (
            f" and {len(parts) - 4} more" if len(parts) > 4 else ""
        )
        first = next(iter(parts.values()))
        text = {
            "screen": f"Open the {_name(where)} screen (`{where}`) and use what changed: {names}.",
            "parent": f"Open the screens `{_name(where)}` (`{where}`) shows for {names}, and use them.",
            "unknown": f"Find where {names} is shown (nothing analysed renders it) and check it still works.",
        }[how]
        items.append(CheckItem(text, Evidence(first.path, first.line, "definition")))

    for r in report.routes[:4]:
        verb = {
            "added": "Call the new route",
            "removed": "Confirm nothing calls the removed route",
            "handler_changed": "Call",
            "reaches_changed": "Call",
        }[r.change]
        items.append(
            CheckItem(
                f"{verb} `{r.method} {r.path}` and check the response.", Evidence(r.file, r.line, "route")
            )
        )

    for m in moves:
        if m.new_path and m.updated and not m.broken:
            importer = m.updated[0]
            items.append(
                CheckItem(
                    f"`{m.old_path.rsplit('/', 1)[-1]}` moved to `{m.new_path}`: "
                    f"check `{_name(importer.path)}` still loads it"
                    + (
                        " (its styles apply)."
                        if m.new_path.endswith((".css", ".scss", ".sass", ".less"))
                        else "."
                    ),
                    Evidence(importer.path, importer.line, "imports", importer.specifier),
                )
            )

    for s in code:
        if s.signature_changed:
            items.append(
                CheckItem(
                    f"`{s.qualname}` takes different arguments now: check every caller passes the new ones.",
                    Evidence(s.path, s.line, "definition"),
                )
            )
    if any(TOOLING_DIR.search(c.path) for c in report.files):
        items.append(CheckItem("Run the database migration forwards and backwards on a copy of real data."))
    for name, ev in report.new_env:
        items.append(CheckItem(f"Set `{name}` in every environment before deploying.", ev))
    if has_tests:
        untested = [s for s in code if s.key in set(report.untested)][:3]
        for s in untested:
            items.append(
                CheckItem(f"Add a test that reaches `{s.qualname}`.", Evidence(s.path, s.line, "definition"))
            )
    return items[:MAX_CHECKLIST]


def app_shell(report: ChangeReport) -> list[str]:
    """Dependents that are the application's shell: root entry files (entry points nothing else
    imports, such as main.jsx) and what only they use (App). Every screen depends on them, so
    listing them says nothing about this change."""
    index = report.after
    entry_files = {p for p, *_ in index.graph.entry_points}
    roots = {p for p in entry_files if not any(e.path != p for e in index.incoming.get(f"file:{p}", []))}
    shell: list[str] = []
    for n in report.dependents:
        users = {e.path for e in index.incoming.get(n.key, [])}
        if node_path(n.key) in roots or (users and users <= roots):
            shell.append(n.key)
    return shell


def review(
    report: ChangeReport, freshness: Freshness, test_files: int, now: datetime | None = None
) -> Review:
    moves = file_moves(report)
    risks = list(report.risks) + _move_risks(moves, report)
    has_tests = test_files > 0
    code = [s for s in report.symbols if not s.test]
    if not has_tests:
        # Every change is untested in a repository without tests: say it once.
        risks = [r for r in risks if r.kind != "untested_change"]
        if code:
            risks.append(
                Risk(
                    "low",
                    "no_tests",
                    "This repository has no test files, so nothing in this change is checked automatically. "
                    "Verify it by hand with the checklist.",
                )
            )
    if freshness.stale(now):
        age = freshness.age_days(now)
        parts = [f"was opened {age} days ago"] * (age is not None and age >= STALE_DAYS)
        if (freshness.commits_behind or 0) >= STALE_COMMITS:
            parts.append(
                f"`{freshness.base_ref or 'its base'}` has gained {freshness.commits_behind} commits since"
            )
        risks.append(
            Risk(
                "medium",
                "stale_change",
                f"This change {' and '.join(parts)}. It may no longer apply cleanly or match the current "
                "code: rebase it and analyse it again before relying on this report.",
            )
        )
    order = {"high": 0, "medium": 1, "low": 2}
    risks.sort(key=lambda r: order[r.level])
    level: RiskLevel | None = risks[0].level if risks else None

    headline = {
        "high": "Likely to break something",
        "medium": "Needs a careful review",
        "low": "Low risk",
        None: "No risk rule matched",
    }[level]
    reasons = [_first_sentence(r.message) for r in risks if r.kind not in ("no_tests",)][:3]
    changed_files = len(report.files)
    scope = (
        f"Changes {len(code)} definition(s) in {changed_files} file(s)"
        + (f", reaching {len({r.key for r in report.routes})} API route(s)" if report.routes else "")
        + "."
    )
    reasons.insert(0, scope)

    confirmed: list[str] = []
    kinds = {r.kind for r in risks}
    if any(s.change == "removed" for s in code) and "removed_still_used" not in kinds:
        confirmed.append("Nothing outside this change still uses a removed definition.")
    if any(s.signature_changed for s in code) and "signature_changed" not in kinds:
        confirmed.append("Every caller of a changed signature was updated in this change.")
    for m in moves:
        if not m.broken:
            if m.new_path and m.updated:
                confirmed.append(
                    f"`{m.old_path}` moved to `{m.new_path}`, and its "
                    + (
                        f"importer `{m.updated[0].path}` was"
                        if len(m.updated) == 1
                        else f"{len(m.updated)} importers were"
                    )
                    + " updated."
                )
            elif m.new_path:
                confirmed.append(f"`{m.old_path}` moved to `{m.new_path}`; nothing imported it by path.")
            else:
                confirmed.append(f"`{m.old_path}` was deleted and nothing imports it.")
    if report.routes and not any(r.change == "removed" and r.callers for r in report.routes):
        confirmed.append("No removed API route is still requested by the frontend.")

    return Review(
        headline=headline,
        level=level,
        reasons=reasons,
        confirmed=confirmed,
        checklist=checklist(report, moves, has_tests),
        moves=moves,
        freshness=freshness,
        test_files=test_files,
        app_shell=app_shell(report),
        risks=risks,
    )


def count_test_files(paths: list[str]) -> int:
    return sum(1 for p in paths if is_test_path(p))
