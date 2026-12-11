"""The reviewer's layer over a change analysis: moved files and their importers, freshness, tests,
the checklist and the verdict. Modelled on a real case: a pull request that moves a stylesheet,
edits vendor components, in a frontend without tests, opened long ago."""

import difflib
from datetime import UTC, datetime, timedelta

from app.analysis.service import analyze_file
from app.changes.analysis import ChangeReport, FileChange, analyze_change
from app.changes.diff import parse_patch
from app.changes.review import Freshness, count_test_files, review
from tests.test_changes import facts_of

NOW = datetime(2026, 12, 12, tzinfo=UTC)
FRESH = Freshness("open", NOW - timedelta(days=2), "main", 1)

BASE = {
    "src/main.jsx": (
        "import React from 'react'\nimport ReactDOM from 'react-dom/client'\nimport App from './App'\n"
        "ReactDOM.createRoot(document.getElementById('root')).render(<App />)\n"
    ),
    "src/App.jsx": (
        "import Vendors from './pages/Vendors'\nexport default function App() {\n  return <Vendors />\n}\n"
    ),
    "src/pages/Vendors.jsx": (
        "import './Vendors.css'\nimport ViewVendor from '../components/ViewVendor'\n"
        "export default function Vendors() {\n  return <ViewVendor />\n}\n"
    ),
    "src/components/ViewVendor.jsx": (
        "export default function ViewVendor() {\n  return <div className='vendor'>Vendor</div>\n}\n"
    ),
    "src/pages/Other.jsx": "import './Vendors.css'\nexport default function Other() {\n  return <p />\n}\n",
}
CSS = ".vendor { color: red; }\n"


def patch(a: str, b: str) -> str:
    return "\n".join(difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=3))


def modified(path: str, head: str) -> FileChange:
    base = BASE[path]
    return FileChange(path, "modified", None, base, head, parse_patch(patch(base, head)))


MOVE_CSS = FileChange("src/styles/Vendors.css", "renamed", "src/pages/Vendors.css", CSS, CSS, None)
VENDORS_UPDATED = modified(
    "src/pages/Vendors.jsx",
    BASE["src/pages/Vendors.jsx"].replace("'./Vendors.css'", "'../styles/Vendors.css'"),
)
VIEW_EDITED = modified(
    "src/components/ViewVendor.jsx",
    BASE["src/components/ViewVendor.jsx"].replace("Vendor</div>", "Vendor!</div>"),
)


def run(changes: list[FileChange], base: dict[str, str] | None = None) -> ChangeReport:
    return analyze_change(facts_of(base or BASE), {}, changes, analyze_file)


def test_a_moved_stylesheet_whose_importers_were_updated_is_confirmed() -> None:
    base = {k: v for k, v in BASE.items() if k != "src/pages/Other.jsx"}
    result = review(run([MOVE_CSS, VENDORS_UPDATED, VIEW_EDITED], base), FRESH, test_files=0, now=NOW)
    move = result.moves[0]
    assert (move.old_path, move.new_path, move.analysed, move.broken) == (
        "src/pages/Vendors.css",
        "src/styles/Vendors.css",
        False,
        False,
    )
    assert [s.path for s in move.updated] == ["src/pages/Vendors.jsx"]
    assert any("Vendors.css` moved" in c and "was updated" in c for c in result.confirmed)
    assert not any("still_imported" in r.kind for r in result.risks)
    assert any("still loads it (its styles apply)" in c.text for c in result.checklist)


def test_a_moved_stylesheet_still_imported_by_the_old_path_is_high_risk() -> None:
    result = review(run([MOVE_CSS, VENDORS_UPDATED]), FRESH, test_files=0, now=NOW)
    risk = next(r for r in result.risks if r.kind == "moved_file_still_imported")
    assert risk.level == "high" and result.level == "high"
    assert [e.path for e in risk.evidence] == ["src/pages/Other.jsx"]
    assert result.headline == "Likely to break something"


def test_a_deleted_file_still_imported_is_high_risk() -> None:
    deleted = FileChange("src/pages/Vendors.css", "removed", None, CSS, None, None)
    result = review(run([deleted]), FRESH, test_files=3, now=NOW)
    assert {r.kind for r in result.risks} >= {"deleted_file_still_imported"}


def test_without_tests_one_statement_replaces_untested_findings() -> None:
    report = run([VIEW_EDITED])
    assert any(r.kind == "untested_change" for r in report.risks)
    result = review(report, FRESH, test_files=0, now=NOW)
    kinds = [r.kind for r in result.risks]
    assert "untested_change" not in kinds and kinds.count("no_tests") == 1
    with_tests = review(report, FRESH, test_files=4, now=NOW)
    assert "untested_change" in [r.kind for r in with_tests.risks]
    assert any(c.text.startswith("Add a test that reaches `ViewVendor`") for c in with_tests.checklist)


def test_the_checklist_names_the_screen_a_changed_component_appears_on() -> None:
    result = review(run([VIEW_EDITED]), FRESH, test_files=0, now=NOW)
    assert result.checklist[0].text == (
        "Open the Vendors screen (`src/pages/Vendors.jsx`) and use what changed: `ViewVendor`."
    )


def test_an_old_pull_request_far_behind_its_base_is_flagged_first_among_medium_risks() -> None:
    stale = Freshness("open", NOW - timedelta(days=640), "main", 47)
    result = review(run([VIEW_EDITED]), stale, test_files=0, now=NOW)
    risk = next(r for r in result.risks if r.kind == "stale_change")
    assert risk.level == "medium"
    assert "opened 640 days ago" in risk.message and "`main` has gained 47 commits" in risk.message
    assert result.headline == "Needs a careful review"
    # Merged or closed pull requests are not "stale": there is nothing left to rebase.
    merged = Freshness("merged", NOW - timedelta(days=640), "main", 47)
    assert "stale_change" not in [r.kind for r in review(run([VIEW_EDITED]), merged, 0, now=NOW).risks]


def test_the_application_shell_is_separated_from_meaningful_dependents() -> None:
    result = review(run([VIEW_EDITED]), FRESH, test_files=0, now=NOW)
    assert "file:src/main.jsx" in result.app_shell
    assert "sym:src/App.jsx#App" in result.app_shell
    assert "sym:src/pages/Vendors.jsx#Vendors" not in result.app_shell


def test_counting_test_files() -> None:
    assert count_test_files(["src/a.js", "tests/test_a.py", "src/a.test.tsx"]) == 2


def test_components_routed_from_app_are_grouped_under_it_and_nested_changes_name_their_component() -> None:
    base = {
        **BASE,
        "src/App.jsx": (
            "import Vendors from './pages/Vendors'\nimport EditVendor from './components/EditVendor'\n"
            "export default function App() {\n  return <><Vendors /><EditVendor /></>\n}\n"
        ),
        "src/components/EditVendor.jsx": (
            "export default function EditVendor() {\n"
            "  function save() {\n    return 1\n  }\n"
            "  return <button onClick={save}>Save</button>\n}\n"
        ),
    }
    edit = base["src/components/EditVendor.jsx"]
    head = edit.replace("return 1", "return 2")
    change = FileChange(
        "src/components/EditVendor.jsx", "modified", None, edit, head, parse_patch(patch(edit, head))
    )
    result = review(run([change], base), FRESH, test_files=0, now=NOW)
    assert result.checklist[0].text == (
        "Open the screens `App` (`src/App.jsx`) shows for `EditVendor`, and use them."
    )
