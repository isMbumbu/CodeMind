"""The change report as Markdown, for pasting into a pull request (or posting from an app).

Every location links to GitHub: lines in changed files at the change's head (base for removed
definitions), lines elsewhere at the indexed commit the analysis read them from.
"""

from __future__ import annotations

from app.api.change_schemas import ChangeReportOut
from app.api.code_schemas import EvidenceOut, ImpactNodeOut, NodeOut

LEVEL = {"high": "🔴 High", "medium": "🟠 Medium", "low": "🟡 Low"}
MAX_ROWS = 25


class _Links:
    def __init__(self, report: ChangeReportOut, source_url: str) -> None:
        self.source = source_url.rstrip("/")
        self.report = report
        self.changed = {f.path for f in report.files}
        self.removed = {f.previous_path or f.path for f in report.files if f.status != "added"}

    def at(self, path: str | None, line: int | None, *, base: bool = False) -> str:
        if not path:
            return ""
        label = f"{path}:{line}" if line else path
        if path in self.changed or (base and path in self.removed):
            sha = self.report.base_sha if base else self.report.head_sha
        else:
            sha = self.report.indexed_sha or self.report.head_sha
        anchor = f"#L{line}" if line else ""
        return f"[{label}]({self.source}/blob/{sha}/{path}{anchor})"

    def evidence(self, e: EvidenceOut) -> str:
        return self.at(e.path, e.line)

    def node(self, n: NodeOut, *, base: bool = False) -> str:
        where = self.at(n.path, n.line, base=base)
        return f"`{n.name}` ({where})" if where else f"`{n.name}`"


def _caller(links: _Links, n: ImpactNodeOut) -> str:
    return f"`{n.node.name}` ({links.evidence(n.evidence)})"


def render(report: ChangeReportOut, source_url: str) -> str:
    links = _Links(report, source_url)
    out: list[str] = []
    level = LEVEL[report.level] if report.level else "No risk rule matched"
    commits = f"`{report.base_sha[:7]}...{report.head_sha[:7]}`"
    subject = f"#{report.number} {report.title}" if report.number else commits
    out.append(f"## CodeMind change risk: {level}")
    out.append("")
    out.append(
        f"[{subject}]({report.url}) · {len(report.files)} files "
        f"(+{report.additions} / -{report.deletions}) · "
        f"{len(report.symbols)} changed definitions · {len(report.dependents)} dependents"
    )

    review = report.review
    if review:
        out += ["", f"**{review.headline}.** " + " ".join(review.reasons)]
        if review.confirmed:
            out += ["", "### Checked and fine", ""]
            out += [f"- ✅ {c}" for c in review.confirmed]
        if review.checklist:
            out += ["", "### What to verify", ""]
            for item in review.checklist:
                cite = f" ({links.evidence(item.evidence)})" if item.evidence else ""
                out.append(f"- [ ] {item.text}{cite}")

    if report.risks:
        out += ["", "### Risks", ""]
        for risk in report.risks:
            cites = ", ".join(links.evidence(e) for e in risk.evidence[:4])
            more = f" and {len(risk.evidence) - 4} more" if len(risk.evidence) > 4 else ""
            out.append(f"- **{LEVEL[risk.level]}** · {risk.message}" + (f" ({cites}{more})" if cites else ""))

    code = [s for s in report.symbols if not s.node.test]
    if code:
        out += ["", "### Changed definitions", ""]
        out += ["| Definition | Change | Dependents | Tests |", "|---|---|---|---|"]
        for s in code[:MAX_ROWS]:
            change = s.change + (", signature changed" if s.signature_changed else "")
            if s.change == "removed":
                tests = "—"
            elif s.covered:
                files = sorted({t.test_file.rsplit("/", 1)[-1] for t in s.tests})
                tests = ", ".join(files[:3]) if files else "reached"
            else:
                tests = "**none**"
            node = links.node(s.node, base=s.change == "removed")
            out.append(f"| {node} | {change} | {s.dependents} | {tests} |")
        if len(code) > MAX_ROWS:
            out.append(f"| … {len(code) - MAX_ROWS} more | | | |")

    if report.routes:
        out += ["", "### API routes", ""]
        words = {
            "added": "added",
            "removed": "removed",
            "handler_changed": "handler changed",
            "reaches_changed": "reaches changed code",
        }
        for route in report.routes:
            where = links.at(route.file, route.line, base=route.change == "removed")
            line = f"- `{route.method} {route.path}` · {words[route.change]} ({where})"
            if route.callers:
                line += " · still requested by " + ", ".join(_caller(links, c) for c in route.callers[:4])
            out.append(line)

    if report.frontend_callers:
        out += ["", "### Frontend code reaching changed routes", ""]
        out += [f"- {_caller(links, c)}" for c in report.frontend_callers[:MAX_ROWS]]

    if report.tests_changed:
        out += ["", f"### Tests changed ({len(report.tests_changed)})", ""]
        out += [f"- `{p}`" for p in report.tests_changed[:MAX_ROWS]]

    if report.notes:
        out += ["", "### Notes", ""]
        out += [f"- {n}" for n in report.notes]
    out += [
        "",
        "<sub>Static analysis by CodeMind: calls through dependency injection, reflection or framework "
        "registration are not visible, and risk levels are rules, not predictions.</sub>",
    ]
    return "\n".join(out) + "\n"
