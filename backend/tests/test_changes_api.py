"""The change-analysis endpoint end to end: index the farmshop fixture through the real pipeline,
then analyse a pull request served by a fake GitHub (no network)."""

import difflib
import json
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.analysis.service import clear_cache
from app.api.routes.changes import get_github
from app.changes import service as change_service
from app.changes.github import GitHubClient
from app.main import app
from tests.test_analysis import FIXTURE
from tests.test_api import index

PHONE = "backend/app/utils/phone.py"
BASE_SHA, HEAD_SHA, MERGE_BASE = "b" * 40, "c" * 40, "a" * 40
HEAD_PHONE = (
    "import re\n"
    "\n"
    "\n"
    "def normalize_phone(raw: str, country: str = '254') -> str:\n"
    '    digits = re.sub(r"\\D", "", raw)\n'
    '    return "+" + country + digits[-9:]\n'
)


@pytest.fixture
def fixture_repo(tmp_path: Path) -> Path:
    root = tmp_path / "farmshop"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("__pycache__"))
    clear_cache()
    change_service.clear_cache()
    return root


def patch(a: str, b: str) -> str:
    return "\n".join(difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=3))


def fake_github(base_phone: str, calls: list[str]) -> Callable[[httpx.Request], httpx.Response]:
    files = [
        {
            "filename": PHONE,
            "status": "modified",
            "patch": patch(base_phone, HEAD_PHONE),
            "additions": 3,
            "deletions": 6,
        },
        {
            "filename": "README.md",
            "status": "modified",
            "patch": "@@ -1 +1 @@\n-a\n+b",
            "additions": 1,
            "deletions": 1,
        },
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url.endswith("/repos/acme/service/pulls/7"):
            return httpx.Response(
                200,
                json={
                    "title": "Support other country codes",
                    "html_url": "https://github.com/acme/service/pull/7",
                    "base": {"sha": BASE_SHA, "ref": "main"},
                    "head": {"sha": HEAD_SHA, "repo": {"full_name": "acme/service"}},
                    "changed_files": 2,
                    "state": "open",
                    "created_at": "2026-12-01T10:00:00Z",
                },
            )
        if "/pulls/7/files" in url:
            return httpx.Response(200, json=files)
        if "/compare/" in url:
            return httpx.Response(200, json={"merge_base_commit": {"sha": MERGE_BASE}, "files": files})
        if "/commits/" in url:
            return httpx.Response(200, text=HEAD_SHA)
        if url == f"https://raw.githubusercontent.com/acme/service/{MERGE_BASE}/{PHONE}":
            return httpx.Response(200, text=base_phone)
        if url == f"https://raw.githubusercontent.com/acme/service/{HEAD_SHA}/{PHONE}":
            return httpx.Response(200, text=HEAD_PHONE)
        if url.endswith("/pulls/404"):
            return httpx.Response(404, json={"message": "Not Found"})
        if url.endswith("/pulls/429"):
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"}, json={})
        return httpx.Response(500)

    return handle


@pytest.fixture
def github_calls(fixture_repo: Path) -> Iterator[list[str]]:
    calls: list[str] = []
    handler = fake_github((fixture_repo / PHONE).read_text(), calls)
    app.dependency_overrides[get_github] = lambda: GitHubClient(transport=httpx.MockTransport(handler))
    yield calls
    app.dependency_overrides.pop(get_github, None)


def analyse(client: TestClient, body: dict[str, object]) -> httpx.Response:
    rid = index(client)["repository"]["id"]
    return client.post(f"/api/repositories/{rid}/changes", json=body)


def test_a_pull_request_report_cites_what_the_change_affects(
    client: TestClient, github_calls: list[str]
) -> None:
    response = analyse(client, {"pull_request": 7})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "pull_request" and body["number"] == 7 and body["base_sha"] == MERGE_BASE

    symbols = {s["node"]["name"]: s for s in body["symbols"]}
    assert {n: s["change"] for n, s in symbols.items()} == {
        "normalize_phone": "modified",
        "unused_helper": "removed",
    }
    phone = symbols["normalize_phone"]
    assert phone["signature_changed"] and phone["covered"]
    assert [d["node"]["key"] for d in phone["direct_dependents"]] == [
        "sym:backend/app/services/registration.py#register"
    ]
    assert phone["routes"] == ["route:POST /api/farmers"]

    # The caller in an untouched file was not updated for the new signature: one medium risk,
    # citing the call. The removed helper had no callers, so it is not a risk.
    assert body["level"] == "medium"
    assert [(r["level"], r["kind"]) for r in body["risks"]] == [("medium", "signature_changed")]
    evidence = body["risks"][0]["evidence"][0]
    assert evidence["path"] == "backend/app/services/registration.py" and evidence["line"] == 12

    # The reviewer's summary: a verdict, what passed, what to verify, and how fresh the change is.
    review = body["review"]
    assert review["headline"] == "Needs a careful review"
    assert review["reasons"][0] == "Changes 2 definition(s) in 2 file(s), reaching 1 API route(s)."
    assert "Nothing outside this change still uses a removed definition." in review["confirmed"]
    checks = [c["text"] for c in review["checklist"]]
    assert "Call `POST /api/farmers` and check the response." in checks
    assert any(c.startswith("`normalize_phone` takes different arguments now") for c in checks)
    assert review["freshness"]["state"] == "open" and review["freshness"]["base_ref"] == "main"
    assert review["freshness"]["stale"] is False
    assert review["test_files"] > 0
    assert "### What to verify" in body["markdown"] and "- [ ] Call `POST /api/farmers`" in body["markdown"]

    assert [(r["key"], r["change"]) for r in body["routes"]] == [
        ("route:POST /api/farmers", "reaches_changed")
    ]
    assert [c["node"]["key"] for c in body["frontend_callers"]] == [
        "sym:frontend/src/api/farmers.ts#registerFarmer"
    ]
    assert {f["path"]: f["analysed"] for f in body["files"]} == {PHONE: True, "README.md": False}

    markdown = body["markdown"]
    assert "## CodeMind change risk: 🟠 Medium" in markdown
    assert f"/blob/{HEAD_SHA}/{PHONE}#L4" in markdown  # changed lines link to the head commit
    assert "registration.py:12" in markdown

    # Only the analysable file's contents were fetched (README.md is listed, not read).
    assert not any("README.md" in c for c in github_calls if "raw.githubusercontent" in c)


def test_results_are_cached_per_commit_pair(client: TestClient, github_calls: list[str]) -> None:
    rid = index(client)["repository"]["id"]
    for _ in range(2):
        assert client.post(f"/api/repositories/{rid}/changes", json={"pull_request": 7}).status_code == 200
    assert sum("raw.githubusercontent" in c for c in github_calls) == 2  # base + head, once


def test_a_commit_range_can_be_compared(client: TestClient, github_calls: list[str]) -> None:
    response = analyse(client, {"base": "main", "head": "feature/phone"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "compare" and body["head_sha"] == HEAD_SHA
    assert body["level"] == "medium"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({}, 422),
        ({"pull_request": 7, "base": "main", "head": "x"}, 422),
        ({"base": "main"}, 422),
        ({"base": "main", "head": "../../etc"}, 422),
        ({"pull_request": 404}, 404),
        ({"pull_request": 429}, 429),
    ],
)
def test_bad_requests_and_github_errors(
    client: TestClient, github_calls: list[str], body: dict[str, object], status: int
) -> None:
    response = analyse(client, body)
    assert response.status_code == status, response.text
    assert json.dumps(response.json())  # a readable error body
