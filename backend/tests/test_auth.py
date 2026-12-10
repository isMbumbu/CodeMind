"""Sign-in, ownership and question quotas (sign-in on)."""

from collections.abc import Iterator
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.answering.llm import LLMError
from app.api.deps import get_github_oauth
from app.auth.github import GitHubAuthError, GitHubUser
from app.core.config import Settings, get_settings
from app.db.models import IndexJob, QuestionUsage, Repository, User, UserSession
from app.ingestion.pipeline import IndexingDeps, run_index_job
from app.main import app
from tests.fakes import FakeChatModel
from tests.test_api import REPO_URL

QUESTION = {"question": "How is the password hash checked?"}


class FakeGitHub:
    def __init__(self) -> None:
        self.users: dict[str, GitHubUser] = {}

    def authorize_url(self, *, state: str, redirect_uri: str) -> str:
        return f"https://github.example/authorize?state={state}&redirect_uri={redirect_uri}"

    def user_for_code(self, *, code: str, redirect_uri: str) -> GitHubUser:
        if code not in self.users:
            raise GitHubAuthError("GitHub did not accept the sign-in. Please try again.")
        return self.users[code]


@pytest.fixture
def auth_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "github_client_id": "client-id",
            "github_client_secret": "client-secret",
            "session_secret": "s" * 32,
            "anon_free_questions": 2,
            "anon_questions_per_ip_per_day": 10,
            "user_daily_questions": 3,
            "admin_github_logins": ["Admin"],
        }
    )


@pytest.fixture
def github() -> FakeGitHub:
    fake = FakeGitHub()
    fake.users = {
        "code-ada": GitHubUser(1, "ada", "Ada Lovelace", "https://avatars.example/1"),
        "code-bob": GitHubUser(2, "bob", None, None),
        "code-admin": GitHubUser(3, "admin", None, None),
    }
    return fake


@pytest.fixture
def browser(client: TestClient, auth_settings: Settings, github: FakeGitHub) -> Iterator[TestClient]:
    """The first browser; `new_browser()` opens more with their own cookie jars."""
    app.dependency_overrides[get_settings] = lambda: auth_settings
    app.dependency_overrides[get_github_oauth] = lambda: github
    yield client


def new_browser() -> TestClient:
    return TestClient(app)


def sign_in(browser: TestClient, code: str) -> None:
    login = browser.get("/api/auth/github/login", follow_redirects=False)
    assert login.status_code == 302
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
    done = browser.get(f"/api/auth/github/callback?code={code}&state={state}", follow_redirects=False)
    assert done.status_code == 302 and done.headers["location"] == "http://localhost:3000/"
    assert "cm_session" in browser.cookies


def demo_repository(session_factory: sessionmaker[Session], deps: IndexingDeps) -> str:
    with session_factory() as db:
        repo = Repository(full_name="acme/service", name="service", source_url=REPO_URL, demo=True)
        db.add(repo)
        db.flush()
        job = IndexJob(repository_id=repo.id)
        db.add(job)
        db.commit()
        repo_id, job_id = repo.id, job.id
    run_index_job(job_id, deps)
    return str(repo_id)


def ask(browser: TestClient, repo_id: str) -> int:
    return browser.post("/api/chat", json={"repository_id": repo_id, **QUESTION}).status_code


# ------------------------------------------------------------------ sign-in


def test_sign_in_creates_a_user_and_a_hashed_session(
    browser: TestClient, session_factory: sessionmaker[Session]
) -> None:
    sign_in(browser, "code-ada")
    me = browser.get("/api/auth/me").json()
    assert me["user"] == {"login": "ada", "name": "Ada Lovelace", "avatar_url": "https://avatars.example/1"}
    assert me["usage"]["plan"] == "user" and me["can_index"] is True
    with session_factory() as db:
        [session] = db.scalars(select(UserSession)).all()
        assert session.token_hash != browser.cookies["cm_session"]  # only the hash is stored
    sign_in(browser, "code-ada")  # signing in again reuses the user
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1


def test_callback_refuses_a_state_from_another_browser(browser: TestClient) -> None:
    browser.get("/api/auth/github/login", follow_redirects=False)
    response = browser.get("/api/auth/github/callback?code=code-ada&state=forged", follow_redirects=False)
    assert "auth_error=" in response.headers["location"]
    assert "cm_session" not in browser.cookies


def test_failed_github_exchange_and_cancel_return_to_the_app_with_an_error(browser: TestClient) -> None:
    login = browser.get("/api/auth/github/login", follow_redirects=False)
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
    bad = browser.get(f"/api/auth/github/callback?code=unknown&state={state}", follow_redirects=False)
    assert "auth_error=GitHub+did+not+accept" in bad.headers["location"]
    cancel = browser.get("/api/auth/github/callback?error=access_denied", follow_redirects=False)
    assert "auth_error=Sign-in+was+cancelled" in cancel.headers["location"]


def test_logout_ends_the_session(browser: TestClient, session_factory: sessionmaker[Session]) -> None:
    sign_in(browser, "code-ada")
    token = browser.cookies["cm_session"]
    assert browser.post("/api/auth/logout").status_code == 204
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(UserSession)) == 0
    browser.cookies.set("cm_session", token)  # a stolen cookie is useless after logout
    assert browser.get("/api/auth/me").json()["user"] is None


# ------------------------------------------------------------------ anonymous visitors


def test_anonymous_visitors_get_two_questions_then_must_sign_in(
    browser: TestClient, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    demo = demo_repository(session_factory, deps)
    me = browser.get("/api/auth/me").json()
    assert me["user"] is None and me["usage"] == {
        "plan": "anonymous",
        "used": 0,
        "limit": 2,
        "remaining": 2,
        "resets_at": None,
    }
    assert me["can_index"] is False
    assert ask(browser, demo) == 200
    assert ask(browser, demo) == 200
    third = browser.post("/api/chat", json={"repository_id": demo, **QUESTION})
    assert third.status_code == 401 and third.json()["detail"]["code"] == "login_required"
    sign_in(browser, "code-ada")
    assert ask(browser, demo) == 200  # signed in: the daily quota applies instead


def test_anonymous_visitors_cannot_index(browser: TestClient) -> None:
    response = browser.post("/api/repositories", json={"url": REPO_URL})
    assert response.status_code == 401 and response.json()["detail"]["code"] == "login_required"


def test_anonymous_visitors_cannot_analyse_pull_requests(
    browser: TestClient, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    # Demo repositories are readable anonymously, but an analysis spends the server's GitHub quota.
    repo_id = demo_repository(session_factory, deps)
    response = browser.post(f"/api/repositories/{repo_id}/changes", json={"pull_request": 1})
    assert response.status_code == 401 and response.json()["detail"]["code"] == "login_required"


def test_clearing_cookies_does_not_reset_the_free_questions_forever(
    browser: TestClient, auth_settings: Settings, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    auth_settings.anon_questions_per_ip_per_day = 3
    demo = demo_repository(session_factory, deps)
    assert [ask(browser, demo) for _ in range(2)] == [200, 200]
    fresh = new_browser()  # same network, no cookies
    assert ask(fresh, demo) == 200
    assert ask(fresh, demo) == 401  # the network's daily allowance is used up


def test_a_failed_answer_does_not_use_a_free_question(
    browser: TestClient, chat_model: FakeChatModel, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    demo = demo_repository(session_factory, deps)

    def broken(_messages: object) -> str:
        raise LLMError("The chat model is unavailable.")

    chat_model.complete = broken  # type: ignore[method-assign]
    assert ask(browser, demo) == 502
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(QuestionUsage)) == 0
    assert browser.get("/api/auth/me").json()["usage"]["remaining"] == 2


# ------------------------------------------------------------------ signed-in users


def test_users_have_a_daily_question_limit(
    browser: TestClient, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    demo = demo_repository(session_factory, deps)
    sign_in(browser, "code-ada")
    assert [ask(browser, demo) for _ in range(3)] == [200, 200, 200]
    over = browser.post("/api/chat", json={"repository_id": demo, **QUESTION})
    assert over.status_code == 429 and over.json()["detail"]["code"] == "daily_limit"
    usage = browser.get("/api/auth/me").json()["usage"]
    assert usage["remaining"] == 0 and usage["resets_at"] is not None


def test_repositories_are_private_to_their_owner(
    browser: TestClient, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    demo = demo_repository(session_factory, deps)
    sign_in(browser, "code-ada")
    created = browser.post("/api/repositories", json={"url": REPO_URL}).json()["repository"]
    mine = created["id"]
    assert created["is_demo"] is False and created["can_manage"] is True
    assert [r["id"] for r in browser.get("/api/repositories").json()] == [mine, demo]

    bob = new_browser()
    sign_in(bob, "code-bob")
    assert [r["id"] for r in bob.get("/api/repositories").json()] == [demo]
    for path in (
        f"/api/repositories/{mine}",
        f"/api/repositories/{mine}/files",
        f"/api/repositories/{mine}/snapshots",
    ):
        assert bob.get(path).status_code == 404  # not even its existence is revealed
    assert bob.post("/api/chat", json={"repository_id": mine, **QUESTION}).status_code == 404
    assert bob.delete(f"/api/repositories/{mine}").status_code == 404
    job_id = created["latest_job"]["id"]
    assert bob.get(f"/api/jobs/{job_id}").status_code == 404

    # Bob indexing the same URL gets his own copy, not Ada's.
    bobs = bob.post("/api/repositories", json={"url": REPO_URL}).json()["repository"]["id"]
    assert bobs not in (mine, demo)
    assert new_browser().get(f"/api/repositories/{mine}").status_code == 404  # anonymous too


def test_only_admins_manage_demos(
    browser: TestClient, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    demo = demo_repository(session_factory, deps)
    sign_in(browser, "code-ada")
    listed = browser.get(f"/api/repositories/{demo}").json()
    assert listed["is_demo"] is True and listed["can_manage"] is False
    assert browser.post(f"/api/repositories/{demo}/reindex").status_code == 403
    assert browser.delete(f"/api/repositories/{demo}").status_code == 403
    admin = new_browser()
    sign_in(admin, "code-admin")  # listed as "Admin": logins compare case-insensitively
    assert admin.get(f"/api/repositories/{demo}").json()["can_manage"] is True
    assert admin.post(f"/api/repositories/{demo}/reindex").status_code == 202


def test_expired_sessions_are_signed_out(browser: TestClient, session_factory: sessionmaker[Session]) -> None:
    from datetime import timedelta

    from app.db.models import utcnow

    sign_in(browser, "code-ada")
    with session_factory() as db:
        session = db.scalars(select(UserSession)).one()
        session.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert browser.get("/api/auth/me").json()["user"] is None


def test_local_mode_needs_no_sign_in(client: TestClient) -> None:
    me = client.get("/api/auth/me").json()
    assert me["auth_enabled"] is False and me["usage"]["plan"] == "local" and me["can_index"] is True
    login = client.get("/api/auth/github/login", follow_redirects=False)
    assert login.status_code == 302 and "auth_error=Sign-in+is+not+set+up" in login.headers["location"]


def test_sign_in_requires_its_secrets(settings: Settings) -> None:
    with pytest.raises(ValueError, match="SESSION_SECRET"):
        Settings(github_client_id="x", github_client_secret="y", session_secret="short")


def test_admins_ask_without_a_daily_limit(
    browser: TestClient, session_factory: sessionmaker[Session], deps: IndexingDeps
) -> None:
    demo = demo_repository(session_factory, deps)
    sign_in(browser, "code-admin")  # listed as "Admin" (user_daily_questions is 3 here)
    me = browser.get("/api/auth/me").json()
    assert me["is_admin"] is True and me["usage"]["limit"] is None and me["usage"]["remaining"] is None
    assert [ask(browser, demo) for _ in range(5)] == [200] * 5
    assert browser.get("/api/auth/me").json()["usage"]["used"] == 5  # still recorded
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(QuestionUsage)) == 5

    ada = new_browser()
    sign_in(ada, "code-ada")  # everyone else keeps the limit
    assert ada.get("/api/auth/me").json()["is_admin"] is False
    assert [ask(ada, demo) for _ in range(4)] == [200, 200, 200, 429]
