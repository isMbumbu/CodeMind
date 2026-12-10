"""Change analysis on a small repository: before/after graphs, changed definitions, impact, tests
and risks. No network: file contents and patches are given directly."""

import difflib

from app.analysis.facts import FileFacts
from app.analysis.service import analyze_file
from app.changes.analysis import ChangeReport, FileChange, analyze_change
from app.changes.diff import parse_patch
from app.ingestion.languages import detect_language

BASE = {
    "api/main.py": (
        "from fastapi import FastAPI\n"
        "from api.service import list_items\n"
        "app = FastAPI()\n"
        "\n"
        "@app.get('/items')\n"
        "def items():\n"
        "    return list_items(10)\n"
        "\n"
        "@app.delete('/items/{item_id}')\n"
        "def remove(item_id: int):\n"
        "    return None\n"
    ),
    "api/service.py": ("def list_items(limit):\n    return []\n\ndef old():\n    return 1\n"),
    "api/use.py": "from api.service import old\n\ndef user():\n    return old()\n",
    "api/report.py": "from api.service import list_items\n\ndef report():\n    return list_items(5)\n",
    "web/client.ts": (
        "export function load() { return fetch('/items') }\n"
        "export function drop(id: string) { return fetch(`/items/${id}`, { method: 'DELETE' }) }\n"
    ),
    "tests/test_items.py": "def test_items(client):\n    client.get('/items')\n",
}
HEAD_MAIN = (
    "from fastapi import FastAPI\n"
    "from api.service import list_items\n"
    "app = FastAPI()\n"
    "\n"
    "@app.get('/items')\n"
    "def items():\n"
    "    return list_items(10, 0)\n"
)
HEAD_SERVICE = (
    "import os\n"
    "\n"
    "def list_items(limit, offset):\n"
    "    return []\n"
    "\n"
    "def fresh():\n"
    "    return os.environ['NEW_KEY']\n"
)


def facts_of(files: dict[str, str]) -> dict[str, FileFacts]:
    out = {}
    for path, content in files.items():
        language = detect_language(path)
        if language and (f := analyze_file(path, language, content)) is not None:
            out[path] = f
    return out


def patch(a: str, b: str) -> str:
    return "\n".join(difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=3))


def modified(path: str, head: str, *, with_patch: bool = True) -> FileChange:
    base = BASE[path]
    return FileChange(
        path, "modified", None, base, head, parse_patch(patch(base, head)) if with_patch else None
    )


def run(changes: list[FileChange]) -> ChangeReport:
    return analyze_change(facts_of(BASE), {}, changes, analyze_file)


def by_name(report: ChangeReport) -> dict[str, str]:
    return {s.qualname: s.change for s in report.symbols}


def test_parse_patch_maps_hunks_to_base_and_head_lines() -> None:
    lines = parse_patch(
        "@@ -2,3 +2,4 @@\n a\n-b\n+B\n+B2\n c\n@@ -10 +11 @@\n-x\n+y\n\\ No newline at end of file"
    )
    assert lines.removed == {3, 10}
    assert lines.added == {3, 4, 11}


def test_changed_definitions_are_classified_and_attributed_innermost() -> None:
    report = run([modified("api/service.py", HEAD_SERVICE), modified("api/main.py", HEAD_MAIN)])
    assert by_name(report) == {
        "list_items": "modified",
        "old": "removed",
        "fresh": "added",
        "items": "modified",
        "remove": "removed",
    }
    list_items = next(s for s in report.symbols if s.qualname == "list_items")
    assert list_items.signature_changed
    # A test requests GET /items, whose handler calls list_items.
    assert list_items.covered


def test_patch_and_definition_comparison_agree() -> None:
    with_patch = run([modified("api/service.py", HEAD_SERVICE)])
    without = run([modified("api/service.py", HEAD_SERVICE, with_patch=False)])
    assert by_name(with_patch) == by_name(without)


def test_risks_point_at_code_the_change_did_not_update() -> None:
    report = run([modified("api/service.py", HEAD_SERVICE), modified("api/main.py", HEAD_MAIN)])
    risks = {r.kind: r for r in report.risks}
    assert report.level == "high"
    # `old` is removed; api/use.py (untouched) still calls it.
    assert "sym:api/use.py#user" in risks["removed_still_used"].nodes
    assert risks["removed_still_used"].evidence[0].path == "api/use.py"
    # DELETE /items/{item_id} is removed; the untouched client still requests it.
    assert "sym:web/client.ts#drop" in risks["removed_route_still_requested"].nodes
    # list_items gained a parameter; api/report.py (untouched) was not updated. api/main.py was.
    assert risks["signature_changed"].nodes == ("sym:api/service.py#list_items", "sym:api/report.py#report")
    # fresh() is new, untested and has no callers: low. It reads a new variable.
    assert (
        risks["untested_change"].level == "low"
        and "sym:api/service.py#fresh" in risks["untested_change"].nodes
    )
    assert [name for name, _ in report.new_env] == ["NEW_KEY"]
    assert report.untested == ["sym:api/service.py#fresh"]


def test_types_are_not_reported_as_untested_and_fixture_manifests_are_not_dependencies() -> None:
    ts = "export interface Props { a: string }\nexport type Id = string\n"
    changes = [
        FileChange("web/types.ts", "added", None, None, ts, parse_patch("@@ -0,0 +1,2 @@\n+a\n+b")),
        FileChange("tests/fixtures/app/package.json", "modified", None, "{}", "{}", parse_patch("")),
        FileChange("web/package.json", "modified", None, "{}", "{}", parse_patch("")),
    ]
    report = run(changes)
    assert {s.qualname: s.kind for s in report.symbols} == {"Props": "type", "Id": "type"}
    assert [(r.kind, r.nodes) for r in report.risks] == [("dependencies_changed", ("file:web/package.json",))]


def test_routes_and_frontend_callers_reached_by_the_change() -> None:
    report = run([modified("api/service.py", HEAD_SERVICE), modified("api/main.py", HEAD_MAIN)])
    routes = {r.key: r.change for r in report.routes}
    assert routes == {"route:DELETE /items/{item_id}": "removed", "route:GET /items": "handler_changed"}
    assert [n.key for n in report.frontend_callers] == ["sym:web/client.ts#load"]
    assert {n.key for n in report.dependents} >= {"sym:api/report.py#report"}


def test_a_moved_file_still_imported_elsewhere_is_high_risk() -> None:
    moved = FileChange(
        "api/services.py",
        "renamed",
        "api/service.py",
        BASE["api/service.py"],
        BASE["api/service.py"],
        parse_patch(""),
    )
    report = run([moved])
    risk = next(r for r in report.risks if r.kind == "moved_file_still_imported")
    assert risk.level == "high"
    assert set(risk.nodes) == {"file:api/main.py", "file:api/use.py", "file:api/report.py"}


def test_a_change_with_nothing_to_report_has_no_level() -> None:
    head = BASE["api/service.py"].replace("return 1", "return 2")
    report = run([modified("api/service.py", head)])
    assert by_name(report) == {"old": "modified"}
    # old() has a caller (api/use.py) but no test reaches it: one medium risk, nothing else.
    assert [(r.level, r.kind) for r in report.risks] == [("medium", "untested_change")]
    docs = run([FileChange("README.md", "modified", None, "a\n", "b\n", parse_patch("@@ -1 +1 @@\n-a\n+b"))])
    assert docs.symbols == [] and docs.risks == [] and docs.level is None


def test_routes_declared_in_test_fixtures_are_not_reported() -> None:
    fixture = "tests/fixtures/shop/main.py"
    content = "app = FastAPI()\n@app.get('/shop')\ndef shop():\n    return 1\n"
    report = run(
        [FileChange(fixture, "added", None, None, content, parse_patch("@@ -0,0 +1,4 @@\n+a\n+b\n+c\n+d"))]
    )
    assert report.routes == [] and report.risks == []
