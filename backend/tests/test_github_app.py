"""The GitHub App: registering it, linking installations to the right user, reading private
repositories with read-only tokens, and keeping them private. GitHub is faked at the HTTP layer
(httpx.MockTransport) with a real RSA key, so the App's JWTs are signed and verified for real."""

import dataclasses
import json
import time
from collections.abc import Iterator
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_github_oauth
from app.api.routes.changes import get_github
from app.api.routes.github_app import get_app_api
from app.changes.github import GitHubClient
from app.core.config import Settings, get_settings
from app.core.providers import get_installation_tokens
from app.db.models import GitHubApp, InstallationAccess, Repository
from app.github_app.api import READ_PERMISSIONS, GitHubAppApi
from app.github_app.crypto import SecretBox, SecretBoxError
from app.github_app.service import InstallationTokens
from app.ingestion.fetch import _token_env
from app.ingestion.pipeline import IndexingDeps
from app.main import app
from tests.fakes import LocalFetcher
from tests.test_auth import FakeGitHub, new_browser, sign_in

KEY = "k" * 40
APP_ID = 4242


@pytest.fixture(scope="module")
def pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


class FakeGitHubServer:
    """Enough of api.github.com and github.com for the App's flows."""

    def __init__(self, pem: str) -> None:
        self.public_key = serialization.load_pem_private_key(pem.encode(), None).public_key()
        self.pem = pem
        self.app_created = False
        # OAuth code -> (GitHub user id, login, installation ids the user can access)
        self.oauth_codes: dict[str, tuple[int, str, list[int]]] = {}
        self.installations = {
            101: {"login": "ismbumbu", "type": "User"},
            202: {"login": "acme-org", "type": "Organization"},
        }
        self.repos = {
            101: [("ismbumbu/photos", True), ("ismbumbu/site", False)],
            202: [("acme-org/payments", True)],
        }
        self.minted: list[tuple[int, dict]] = []  # type: ignore[type-arg]
        self.revoked: list[str] = []
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _app_jwt_ok(self, request: httpx.Request) -> bool:
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        try:
            claims = jwt.decode(token, self.public_key, algorithms=["RS256"])  # type: ignore[arg-type]
        except jwt.PyJWTError:
            return False
        return bool(claims["iss"] == str(APP_ID) and claims["exp"] - claims["iat"] <= 600)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if method == "POST" and path == "/app-manifests/manifest-code/conversions":
            self.app_created = True
            return httpx.Response(
                201,
                json={
                    "id": APP_ID,
                    "slug": "codemind-ismbumbu",
                    "owner": {"login": "isMbumbu"},
                    "html_url": "https://github.com/apps/codemind-ismbumbu",
                    "client_id": "Iv23app",
                    "client_secret": "app-client-secret",
                    "pem": self.pem,
                    "webhook_secret": None,
                },
            )
        if path.startswith("/app/installations/") and path.endswith("/access_tokens"):
            if not self._app_jwt_ok(request):
                return httpx.Response(401, json={"message": "Bad JWT"})
            inst = int(path.split("/")[3])
            if inst not in self.installations:
                return httpx.Response(404, json={"message": "Not Found"})
            self.minted.append((inst, json.loads(request.content)))
            expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
            return httpx.Response(201, json={"token": f"inst-{inst}", "expires_at": expires})
        if path == "/installation/repositories":
            inst = int(request.headers["authorization"].removeprefix("Bearer inst-"))
            repos = [
                {
                    "full_name": name,
                    "html_url": f"https://github.com/{name}",
                    "private": private,
                    "default_branch": "main",
                }
                for name, private in self.repos[inst]
            ]
            return httpx.Response(200, json={"total_count": len(repos), "repositories": repos})
        if request.url.host == "github.com" and path == "/login/oauth/access_token":
            form = parse_qs(request.content.decode())
            code = form["code"][0]
            if code not in self.oauth_codes or form["client_secret"][0] != "app-client-secret":
                return httpx.Response(200, json={"error_description": "The code is incorrect or expired."})
            return httpx.Response(200, json={"access_token": f"user-{code}"})
        if path == "/user":
            code = request.headers["authorization"].removeprefix("Bearer user-")
            uid, login, _ = self.oauth_codes[code]
            return httpx.Response(200, json={"id": uid, "login": login})
        if path == "/user/installations":
            code = request.headers["authorization"].removeprefix("Bearer user-")
            ids = self.oauth_codes[code][2]
            items = [
                {
                    "id": i,
                    "account": {
                        "login": self.installations[i]["login"],
                        "type": self.installations[i]["type"],
                    },
                }
                for i in ids
            ]
            return httpx.Response(200, json={"total_count": len(items), "installations": items})
        if method == "DELETE" and path == "/applications/Iv23app/token":
            self.revoked.append(json.loads(request.content)["access_token"])
            return httpx.Response(204)
        return httpx.Response(404, json={"message": f"unexpected {method} {request.url}"})


@pytest.fixture
def server(pem: str) -> FakeGitHubServer:
    return FakeGitHubServer(pem)


@pytest.fixture
def tokens(server: FakeGitHubServer) -> InstallationTokens:
    return InstallationTokens(GitHubAppApi(transport=server.transport()), SecretBox(KEY))


@pytest.fixture
def deps(deps: IndexingDeps, tokens: InstallationTokens) -> IndexingDeps:
    """Indexing jobs (run inline by the dispatcher) read private repositories with the App."""
    # The indexer's embedding model is hosted here, so private code must not be embedded.
    settings = deps.settings.model_copy(
        update={"embedding_base_url": "https://embeddings.example/v1", "openai_base_url": None}
    )
    return dataclasses.replace(deps, tokens=tokens, settings=settings)


@pytest.fixture
def app_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "github_client_id": "client-id",
            "github_client_secret": "client-secret",
            "session_secret": "s" * 32,
            "data_encryption_key": KEY,
            "admin_github_logins": ["isMbumbu"],
            "chat_base_url": "https://api.groq.com/openai/v1",
            "chat_api_key": "test",
            "embedding_base_url": "http://host.docker.internal:11434/v1",
        }
    )


@pytest.fixture
def browser(
    client: TestClient, app_settings: Settings, server: FakeGitHubServer, tokens: InstallationTokens
) -> Iterator[TestClient]:
    github = FakeGitHub()
    from app.auth.github import GitHubUser

    github.users = {
        "code-me": GitHubUser(7, "isMbumbu", None, None),
        "code-eve": GitHubUser(8, "eve", None, None),
    }
    app.dependency_overrides.update(
        {
            get_settings: lambda: app_settings,
            get_github_oauth: lambda: github,
            get_app_api: lambda: GitHubAppApi(transport=server.transport()),
            get_installation_tokens: lambda: tokens,
        }
    )
    yield client


def _register(browser: TestClient) -> None:
    page = browser.get("/api/github-app/register")
    assert page.status_code == 200, page.text
    state = parse_qs(urlparse(page.text.split('action="')[1].split('"')[0].replace("&amp;", "&")).query)[
        "state"
    ][0]
    done = browser.get(f"/api/github-app/created?code=manifest-code&state={state}", follow_redirects=False)
    assert done.status_code == 302, done.text
    assert done.headers["location"] == "https://github.com/apps/codemind-ismbumbu/installations/new"


def _install(
    browser: TestClient, server: FakeGitHubServer, code: str, user: tuple[int, str, list[int]]
) -> str:
    """GitHub's redirect after installing (request_oauth_on_install): returns where it lands."""
    server.oauth_codes[code] = user
    done = browser.get(
        f"/api/github-app/callback?code={code}&installation_id={user[2][0]}&setup_action=install",
        follow_redirects=False,
    )
    assert done.status_code == 302
    return str(done.headers["location"])


@pytest.fixture
def connected(browser: TestClient, server: FakeGitHubServer) -> TestClient:
    sign_in(browser, "code-me")
    _register(browser)
    landed = _install(browser, server, "oauth-me", (7, "isMbumbu", [101]))
    assert "github_app=connected" in landed, landed
    return browser


# --- encryption ---------------------------------------------------------------------------------


def test_secrets_are_encrypted_and_tied_to_the_key() -> None:
    box = SecretBox(KEY)
    sealed = box.encrypt("-----BEGIN PRIVATE KEY-----")
    assert "PRIVATE KEY" not in sealed
    assert box.decrypt(sealed) == "-----BEGIN PRIVATE KEY-----"
    with pytest.raises(SecretBoxError):
        SecretBox("x" * 40).decrypt(sealed)
    with pytest.raises(ValueError):
        SecretBox("short")


# --- registering ----------------------------------------------------------------------------------


def test_admin_registers_the_app_from_a_read_only_manifest(
    browser: TestClient, server: FakeGitHubServer, session_factory: sessionmaker[Session], pem: str
) -> None:
    sign_in(browser, "code-me")
    page = browser.get("/api/github-app/register")
    manifest = json.loads(page.text.split('name="manifest" value="')[1].split('"')[0].replace("&quot;", '"'))
    assert manifest["default_permissions"] == {
        "contents": "read",
        "metadata": "read",
        "pull_requests": "read",
    }
    assert manifest["callback_urls"] == ["http://localhost:8000/api/github-app/callback"]
    assert manifest["request_oauth_on_install"] is True

    _register(browser)

    with session_factory() as db:
        row = db.scalars(select(GitHubApp)).one()
        assert row.slug == "codemind-ismbumbu"
        assert pem not in row.private_key_enc and "app-client-secret" not in row.client_secret_enc
        assert SecretBox(KEY).decrypt(row.private_key_enc) == pem
    status = browser.get("/api/github-app/status").json()
    assert status["configured"] and status["can_register"]
    assert status["private_chat"] is False and status["private_semantic"] is True


def test_only_admins_register_the_app(browser: TestClient, server: FakeGitHubServer) -> None:
    sign_in(browser, "code-eve")
    assert browser.get("/api/github-app/register").status_code == 403
    assert not browser.get("/api/github-app/status").json()["can_register"]


def test_creating_with_a_forged_state_is_refused(browser: TestClient, server: FakeGitHubServer) -> None:
    sign_in(browser, "code-me")
    browser.get("/api/github-app/register")
    done = browser.get("/api/github-app/created?code=manifest-code&state=forged", follow_redirects=False)
    assert "github_app=error" in done.headers["location"]
    assert not server.app_created


def test_the_app_needs_an_encryption_key(browser: TestClient, app_settings: Settings) -> None:
    no_key = app_settings.model_copy(update={"data_encryption_key": ""})
    app.dependency_overrides[get_settings] = lambda: no_key
    sign_in(browser, "code-me")
    assert browser.get("/api/github-app/register").status_code == 404
    assert browser.get("/api/github-app/status").json()["enabled"] is False


# --- linking installations ----------------------------------------------------------------------


def test_installing_links_the_installation_to_the_signed_in_user(
    connected: TestClient, server: FakeGitHubServer, session_factory: sessionmaker[Session]
) -> None:
    status = connected.get("/api/github-app/status").json()
    assert [(i["id"], i["account_login"]) for i in status["installations"]] == [(101, "ismbumbu")]
    assert server.revoked == ["user-oauth-me"]  # the user's token is used once and revoked


def test_a_callback_for_another_github_account_links_nothing(
    browser: TestClient, server: FakeGitHubServer, session_factory: sessionmaker[Session]
) -> None:
    sign_in(browser, "code-eve")
    sign_in(browser, "code-me")  # signed in to CodeMind as isMbumbu...
    _register(browser)
    # ...but the GitHub authorization came back for eve (e.g. a forged or swapped link).
    landed = _install(browser, server, "oauth-eve", (8, "eve", [202]))
    assert "github_app=error" in landed and "eve" in landed
    with session_factory() as db:
        assert db.scalars(select(InstallationAccess)).all() == []


def test_connect_relinks_and_drops_installations_github_no_longer_confirms(
    connected: TestClient, server: FakeGitHubServer
) -> None:
    start = connected.get("/api/github-app/connect", follow_redirects=False)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    server.oauth_codes["oauth-again"] = (7, "isMbumbu", [202])  # 101 removed, an org added
    done = connected.get(f"/api/github-app/callback?code=oauth-again&state={state}", follow_redirects=False)
    assert "github_app=connected" in done.headers["location"]
    ids = [i["id"] for i in connected.get("/api/github-app/status").json()["installations"]]
    assert ids == [202]


def test_connect_without_installation_needs_our_state(
    connected: TestClient, server: FakeGitHubServer
) -> None:
    server.oauth_codes["oauth-x"] = (7, "isMbumbu", [202])
    done = connected.get("/api/github-app/callback?code=oauth-x&state=forged", follow_redirects=False)
    assert "github_app=error" in done.headers["location"]


# --- private repositories -----------------------------------------------------------------------


def test_lists_and_indexes_a_private_repository_with_a_read_only_token(
    connected: TestClient, server: FakeGitHubServer, fetcher: LocalFetcher
) -> None:
    choices = connected.get("/api/github-app/repositories").json()
    assert [(r["full_name"], r["private"], r["added"]) for r in choices["repositories"]] == [
        ("ismbumbu/photos", True, False),
        ("ismbumbu/site", False, False),
    ]

    added = connected.post(
        "/api/github-app/repositories", json={"installation_id": 101, "full_name": "isMbumbu/photos"}
    )

    assert added.status_code == 202, added.text
    repo = connected.get(f"/api/repositories/{added.json()['repository']['id']}").json()
    assert repo["full_name"] == "ismbumbu/photos" and repo["private"] is True
    assert repo["answers_available"] is False  # the chat model is hosted
    assert repo["status"] == "ready" and repo["search_mode"] == "keyword"  # never embedded by a hosted model
    assert fetcher.tokens == ["inst-101"]
    assert server.minted == [(101, {"permissions": READ_PERMISSIONS})]
    again = connected.get("/api/github-app/repositories").json()["repositories"]
    assert [r["added"] for r in again] == [True, False]


def test_private_repositories_are_invisible_to_other_users(connected: TestClient) -> None:
    repo_id = connected.post(
        "/api/github-app/repositories", json={"installation_id": 101, "full_name": "ismbumbu/photos"}
    ).json()["repository"]["id"]

    eve = new_browser()
    sign_in(eve, "code-eve")
    assert eve.get(f"/api/repositories/{repo_id}").status_code == 404
    assert repo_id not in [r["id"] for r in eve.get("/api/repositories").json()]
    anonymous = new_browser()
    assert anonymous.get(f"/api/repositories/{repo_id}").status_code == 404
    # Nor can eve add it through an installation she was not linked to.
    taken = eve.post(
        "/api/github-app/repositories", json={"installation_id": 101, "full_name": "ismbumbu/photos"}
    )
    assert taken.status_code == 404


def test_only_repositories_the_installation_covers_can_be_added(connected: TestClient) -> None:
    response = connected.post(
        "/api/github-app/repositories", json={"installation_id": 101, "full_name": "acme-org/payments"}
    )
    assert response.status_code == 404
    assert "cannot read" in response.json()["detail"]


def test_questions_about_the_private_repository_are_refused(connected: TestClient) -> None:
    repo_id = connected.post(
        "/api/github-app/repositories", json={"installation_id": 101, "full_name": "ismbumbu/photos"}
    ).json()["repository"]["id"]
    response = connected.post(
        "/api/chat", json={"repository_id": repo_id, "question": "How are photos stored?"}
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "private_hosted_model"


def test_change_risk_reads_the_private_repository_with_the_installation_token(
    connected: TestClient,
) -> None:
    repo_id = connected.post(
        "/api/github-app/repositories", json={"installation_id": 101, "full_name": "ismbumbu/photos"}
    ).json()["repository"]["id"]
    seen: list[str] = []

    def github(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(404, json={"message": "Not Found"})

    app.dependency_overrides[get_github] = lambda: GitHubClient(
        "server-token", transport=httpx.MockTransport(github)
    )
    response = connected.post(f"/api/repositories/{repo_id}/changes", json={"pull_request": 1})

    assert response.status_code == 404  # the fake has no pull requests
    assert seen and set(seen) == {"Bearer inst-101"}  # never the server's own token


def test_a_removed_installation_fails_indexing_with_a_clear_message(
    connected: TestClient, server: FakeGitHubServer, tokens: InstallationTokens
) -> None:
    repo_id = connected.post(
        "/api/github-app/repositories", json={"installation_id": 101, "full_name": "ismbumbu/photos"}
    ).json()["repository"]["id"]
    del server.installations[101]
    tokens._cache.clear()

    job_id = connected.post(f"/api/repositories/{repo_id}/reindex").json()["job"]["id"]
    job = connected.get(f"/api/jobs/{job_id}").json()

    assert job["status"] == "failed"
    assert "no longer installed" in job["error"]


def test_tokens_are_cached_until_shortly_before_they_expire(
    tokens: InstallationTokens, server: FakeGitHubServer, session_factory: sessionmaker[Session], pem: str
) -> None:
    from app.github_app.api import AppCredentials
    from app.github_app.service import store_app

    with session_factory() as db:
        store_app(
            db,
            SecretBox(KEY),
            AppCredentials(APP_ID, "s", "o", "https://github.com/apps/s", "Iv23app", "secret", pem, None),
        )
        db.commit()
        assert tokens.token(db, 101) == tokens.token(db, 101) == "inst-101"
        assert len(server.minted) == 1
        tokens._cache[101] = ("stale", time.time() + 60)  # expires within the safety margin
        assert tokens.token(db, 101) == "inst-101"
        assert len(server.minted) == 2


def test_public_repositories_need_no_token(
    tokens: InstallationTokens, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        assert tokens.for_repository(db, Repository(full_name="a/b", name="b", source_url="x")) is None


def test_clone_credentials_never_reach_the_command_line() -> None:
    env = _token_env("ghs_secret")
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert "ghs_secret" not in env["GIT_CONFIG_VALUE_0"]  # base64 inside a basic-auth header
    assert _token_env(None) == {}


def test_anyone_who_signs_in_can_connect_their_own_organization(
    browser: TestClient, server: FakeGitHubServer, fetcher: LocalFetcher
) -> None:
    """A hosted instance: the owner registered the App once; any other GitHub user installs it on
    their own account or organization and uses everything, without being an admin."""
    sign_in(browser, "code-me")
    _register(browser)
    eve = new_browser()
    sign_in(eve, "code-eve")
    status = eve.get("/api/github-app/status").json()
    assert status["configured"] and not status["can_register"] and status["install_url"]

    landed = _install(eve, server, "oauth-eve", (8, "eve", [202]))  # eve installed it on acme-org

    assert "github_app=connected" in landed
    choices = eve.get("/api/github-app/repositories").json()["repositories"]
    assert [(c["full_name"], c["private"]) for c in choices] == [("acme-org/payments", True)]
    added = eve.post(
        "/api/github-app/repositories", json={"installation_id": 202, "full_name": "acme-org/payments"}
    )
    assert added.status_code == 202, added.text
    repo_id = added.json()["repository"]["id"]
    assert eve.get(f"/api/repositories/{repo_id}").json()["status"] == "ready"
    assert eve.get(f"/api/repositories/{repo_id}/graph").status_code == 200
    # The owner of the server cannot see eve's private repository either.
    assert browser.get(f"/api/repositories/{repo_id}").status_code == 404
