"""Isolation between accounts. One user's repositories, files, graph, answers, change reports and
jobs are invisible to every other account and to visitors who are not signed in, through every
endpoint, including endpoints added later. Demos are public only by an admin's explicit choice."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Repository
from app.main import app
from tests.test_api import REPO_URL, index
from tests.test_auth import auth_settings, browser, github, new_browser, sign_in  # noqa: F401

# Request bodies for state-changing endpoints. A new POST/PUT/PATCH endpoint on a repository must
# be added here, or the walk below fails, so it cannot be added without being checked.
BODIES = {
    "/api/repositories/{repository_id}/changes": {"pull_request": 1},
    "/api/repositories/{repository_id}/demo": {"demo": True},
    "/api/repositories/{repository_id}/reindex": None,
}
DUMMY_QUERY = {"q": "x", "target": "file:x.py", "start": "file:x.py", "path": "x.py", "depth": 1}


def _scoped_routes() -> list[tuple[str, str]]:
    """Every (method, path) taking a repository or job id, from the app's own OpenAPI schema (full
    paths with prefixes, whatever the framework's internal route objects look like)."""
    routes = []
    for path, operations in app.openapi()["paths"].items():
        if "{repository_id}" in path or "{job_id}" in path:
            routes.extend((method.upper(), path) for method in sorted(operations))
    return routes


def _call(client: TestClient, method: str, path: str, repo_id: str, job_id: str) -> int:
    url = path.replace("{repository_id}", repo_id).replace("{job_id}", job_id)
    if method in {"POST", "PUT", "PATCH"}:
        assert path in BODIES, f"{method} {path} is not covered: add its body to BODIES"
        body = BODIES[path]
        return client.request(method, url, json=body).status_code
    return client.request(method, url, params=DUMMY_QUERY).status_code


def test_the_walk_covers_every_repository_endpoint() -> None:
    paths = {p for _, p in _scoped_routes()}
    assert len(_scoped_routes()) >= 11
    # A sanity floor: these exist today; the walk discovers any new ones by itself.
    assert {
        "/api/repositories/{repository_id}",
        "/api/repositories/{repository_id}/files",
        "/api/repositories/{repository_id}/file",
        "/api/repositories/{repository_id}/graph",
        "/api/repositories/{repository_id}/impact",
        "/api/repositories/{repository_id}/trace",
        "/api/repositories/{repository_id}/changes",
        "/api/repositories/{repository_id}/snapshots",
        "/api/jobs/{job_id}",
    } <= paths


def test_another_account_gets_not_found_on_every_endpoint(browser: TestClient) -> None:  # noqa: F811
    sign_in(browser, "code-ada")
    made = index(browser)
    repo_id, job_id = made["repository"]["id"], made["job"]["id"]
    assert browser.get(f"/api/repositories/{repo_id}").status_code == 200

    bob = new_browser()
    sign_in(bob, "code-bob")
    anonymous = new_browser()
    for method, path in _scoped_routes():
        assert _call(bob, method, path, repo_id, job_id) == 404, f"bob: {method} {path}"
        assert _call(anonymous, method, path, repo_id, job_id) in {401, 404}, f"anonymous: {method} {path}"

    # Nor through the request body, nor the listing.
    answer = bob.post("/api/chat", json={"repository_id": repo_id, "question": "How does login work?"})
    assert answer.status_code == 404
    assert repo_id not in [r["id"] for r in bob.get("/api/repositories").json()]
    assert repo_id not in [r["id"] for r in anonymous.get("/api/repositories").json()]
    # And ada's repository is untouched by bob's attempts (re-index, delete, publish).
    assert browser.get(f"/api/repositories/{repo_id}").json()["is_demo"] is False


def test_the_same_repository_is_a_separate_copy_per_account(browser: TestClient) -> None:  # noqa: F811
    sign_in(browser, "code-ada")
    adas = index(browser)["repository"]["id"]
    bob = new_browser()
    sign_in(bob, "code-bob")
    bobs = index(bob)["repository"]["id"]
    assert adas != bobs
    bob.delete(f"/api/repositories/{bobs}")
    assert browser.get(f"/api/repositories/{adas}").status_code == 200


def _ownerless(session_factory: sessionmaker[Session], **fields: object) -> str:
    with session_factory() as db:
        repo = Repository(full_name="acme/legacy", name="legacy", source_url=REPO_URL, **fields)
        db.add(repo)
        db.commit()
        return str(repo.id)


def test_no_owner_does_not_mean_public(
    browser: TestClient,  # noqa: F811
    session_factory: sessionmaker[Session],
) -> None:
    """Repositories indexed in local mode (before sign-in) have no owner: they stay hidden."""
    repo_id = _ownerless(session_factory)
    sign_in(browser, "code-ada")
    assert browser.get(f"/api/repositories/{repo_id}").status_code == 404
    assert repo_id not in [r["id"] for r in browser.get("/api/repositories").json()]
    assert new_browser().get(f"/api/repositories/{repo_id}").status_code == 404
    # Admins see it, so they can publish or delete it.
    admin = new_browser()
    sign_in(admin, "code-admin")
    assert repo_id in [r["id"] for r in admin.get("/api/repositories").json()]


def test_only_admins_publish_demos_and_never_private_ones(
    browser: TestClient,  # noqa: F811
    session_factory: sessionmaker[Session],
) -> None:
    repo_id = _ownerless(session_factory)
    admin = new_browser()
    sign_in(admin, "code-admin")
    published = admin.post(f"/api/repositories/{repo_id}/demo", json={"demo": True})
    assert published.status_code == 200 and published.json()["is_demo"] is True

    visitor = new_browser()
    assert visitor.get(f"/api/repositories/{repo_id}").status_code == 200
    sign_in(browser, "code-ada")
    assert browser.get(f"/api/repositories/{repo_id}").json()["can_manage"] is False
    # Someone who is not an admin can neither publish nor withdraw it.
    assert browser.post(f"/api/repositories/{repo_id}/demo", json={"demo": False}).status_code == 403
    assert browser.delete(f"/api/repositories/{repo_id}").status_code == 403

    # Even an admin cannot publish their own private repository.
    with session_factory() as db:
        repo = db.get(Repository, uuid.UUID(repo_id))
        assert repo is not None
        repo.demo, repo.private = False, True
        db.commit()
    assert admin.post(f"/api/repositories/{repo_id}/demo", json={"demo": True}).status_code == 409


def test_the_database_refuses_a_private_demo(session_factory: sessionmaker[Session]) -> None:
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError), session_factory() as db:
        db.add(Repository(full_name="a/b", name="b", source_url=REPO_URL, private=True, demo=True))
        db.commit()
