"""API protection: security headers, where state-changing requests may come from, request size,
client addresses behind proxies, production settings, admins by GitHub id, and rate limits."""

import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.core.config import Settings, get_settings
from app.core.ratelimit import Limit, MemoryRateLimiter, RateLimited, RedisRateLimiter
from app.core.security import SecurityMiddleware, client_ip
from app.main import app, create_app
from tests.fakes import FakeChatModel
from tests.test_api import REPO_URL, index
from tests.test_auth import auth_settings, browser, github, new_browser, sign_in  # noqa: F401

FRONTEND = "http://localhost:3000"


# --- headers, origin, size ----------------------------------------------------------------------


def test_api_responses_carry_security_headers(client: TestClient) -> None:
    response = client.get("/api/repositories")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"  # responses can hold private code
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert "strict-transport-security" not in response.headers  # not served over HTTPS here


def test_errors_and_cors_preflights_carry_them_too(client: TestClient) -> None:
    missing = client.get("/api/repositories/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404 and missing.headers["x-content-type-options"] == "nosniff"
    preflight = client.options(
        "/api/chat", headers={"Origin": FRONTEND, "Access-Control-Request-Method": "POST"}
    )
    assert preflight.headers["access-control-allow-origin"] == FRONTEND
    assert preflight.headers["x-frame-options"] == "DENY"


def test_state_changing_requests_from_other_sites_are_refused(client: TestClient) -> None:
    evil = client.post(
        "/api/repositories", json={"url": REPO_URL}, headers={"Origin": "https://evil.example"}
    )
    assert evil.status_code == 403
    sneaky = client.post(
        "/api/repositories", json={"url": REPO_URL}, headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert sneaky.status_code == 403
    sandboxed = client.post("/api/repositories", json={"url": REPO_URL}, headers={"Origin": "null"})
    assert sandboxed.status_code == 403
    # The frontend, and clients that are not browsers (no Origin), are unaffected.
    assert (
        client.post("/api/repositories", json={"url": REPO_URL}, headers={"Origin": FRONTEND}).status_code
        == 202
    )
    assert client.post("/api/repositories", json={"url": REPO_URL}).status_code == 202
    # Reading is not state-changing.
    assert client.get("/api/repositories", headers={"Origin": "https://evil.example"}).status_code == 200


def test_oversized_requests_are_refused(client: TestClient) -> None:
    huge = "x" * 300_000
    response = client.post("/api/chat", content=huge, headers={"Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.headers["x-content-type-options"] == "nosniff"


async def _echo(request: Request) -> JSONResponse:
    return JSONResponse({"bytes": len(await request.body())})


def _tiny_app(**kwargs: object) -> TestClient:
    inner = Starlette(routes=[Route("/api/echo", _echo, methods=["POST"])])
    options = {"allowed_origins": [FRONTEND], "max_request_bytes": 1_000, "hsts": False, **kwargs}
    return TestClient(SecurityMiddleware(inner, **options))  # type: ignore[arg-type]


def test_bodies_without_a_declared_length_are_counted() -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(5):
            yield b"x" * 400

    with _tiny_app() as tiny:
        assert tiny.post("/api/echo", content=chunks()).status_code == 413
        assert tiny.post("/api/echo", content=b"x" * 900).json() == {"bytes": 900}


def test_hsts_only_in_production() -> None:
    with _tiny_app(hsts=True) as tiny:
        assert (
            "max-age=31536000" in tiny.post("/api/echo", content=b"{}").headers["strict-transport-security"]
        )


# --- client addresses behind proxies ---------------------------------------------------------------


def test_forwarded_addresses_are_believed_only_from_trusted_proxies() -> None:
    # No trusted proxies: X-Forwarded-For is ignored, so a client cannot pick its own address.
    assert client_ip("203.0.113.9", "1.2.3.4", []) == "203.0.113.9"
    # From an untrusted peer it is ignored too.
    assert client_ip("203.0.113.9", "1.2.3.4", ["10.0.0.0/8"]) == "203.0.113.9"
    # Behind a trusted proxy: the rightmost address that is not a trusted proxy.
    assert client_ip("10.0.0.2", "1.2.3.4, 198.51.100.7, 10.0.0.5", ["10.0.0.0/8"]) == "198.51.100.7"
    assert client_ip("10.0.0.2", None, ["10.0.0.0/8"]) == "10.0.0.2"


# --- production settings -----------------------------------------------------------------------------


def _settings(**overrides: object) -> Settings:
    base = get_settings().model_dump()
    base.update(overrides)
    return Settings.model_validate(base)


def test_production_refuses_unsafe_settings() -> None:
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        _settings(public_api_url="https://api.codemind.example", frontend_url="https://codemind.example")
    with pytest.raises(ValidationError, match="https FRONTEND_URL"):
        _settings(public_api_url="https://api.codemind.example", cookie_secure=True)
    with pytest.raises(ValidationError, match="COOKIE_SAMESITE=none"):
        _settings(cookie_samesite="none")
    ok = _settings(
        public_api_url="https://api.codemind.example",
        frontend_url="https://codemind.example",
        cookie_secure=True,
    )
    assert ok.production and not ok.docs_enabled
    assert "https://codemind.example" in ok.allowed_origins


def test_docs_are_hidden_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    production = _settings(
        public_api_url="https://api.codemind.example",
        frontend_url="https://codemind.example",
        cookie_secure=True,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: production)
    with TestClient(create_app()) as hosted:
        assert hosted.get("/docs").status_code == 404
        assert hosted.get("/openapi.json").status_code == 404
        assert "max-age" in hosted.get("/health").headers["strict-transport-security"]


# --- admins ------------------------------------------------------------------------------------------


def test_admins_are_matched_by_github_id_when_ids_are_set() -> None:
    by_login = _settings(admin_github_logins=["Owner"])
    assert by_login.is_admin(1, "owner")
    by_id = _settings(admin_github_logins=["Owner"], admin_github_ids=[42])
    assert by_id.is_admin(42, "renamed-owner")
    assert not by_id.is_admin(7, "owner")  # someone who claimed the old login


def test_a_claimed_login_is_not_admin(browser: TestClient, auth_settings: Settings) -> None:  # noqa: F811
    pinned = auth_settings.model_copy(update={"admin_github_ids": [99]})
    app.dependency_overrides[get_settings] = lambda: pinned
    sign_in(browser, "code-admin")  # login "admin" is listed, but GitHub id 3 is not
    assert browser.get("/api/auth/me").json()["is_admin"] is False


# --- rate limits ---------------------------------------------------------------------------------------


def _limited(auth_settings: Settings, **limits: int) -> Settings:  # noqa: F811
    return auth_settings.model_copy(update={"rate_limits_enabled": True, **limits})


def test_questions_are_rate_limited_per_user_with_retry_after(
    browser: TestClient,  # noqa: F811
    auth_settings: Settings,  # noqa: F811
    chat_model: FakeChatModel,
) -> None:
    settings = _limited(auth_settings, rate_limit_questions_per_minute=2, user_daily_questions=50)
    app.dependency_overrides[get_settings] = lambda: settings
    sign_in(browser, "code-ada")
    repo_id = index(browser)["repository"]["id"]
    ask = {"repository_id": repo_id, "question": "How does `authenticate` work?"}

    assert browser.post("/api/chat", json=ask).status_code == 200
    assert browser.post("/api/chat", json=ask).status_code == 200
    third = browser.post("/api/chat", json=ask)

    assert third.status_code == 429
    assert third.json()["detail"]["code"] == "rate_limited"
    assert 1 <= int(third.headers["retry-after"]) <= 60
    assert len([c for c in chat_model.calls if "Classify" not in c[0]["content"]]) <= 2
    # A limited question does not use up the daily quota.
    assert browser.get("/api/auth/me").json()["usage"]["used"] == 2
    # Another user has their own limit.
    bob = new_browser()
    sign_in(bob, "code-bob")
    assert bob.post("/api/chat", json=ask).status_code != 429


def test_admins_are_exempt(browser: TestClient, auth_settings: Settings) -> None:  # noqa: F811
    settings = _limited(auth_settings, rate_limit_indexing_per_hour=1)
    app.dependency_overrides[get_settings] = lambda: settings
    sign_in(browser, "code-admin")
    for _ in range(3):
        assert browser.post("/api/repositories", json={"url": REPO_URL}).status_code == 202


def test_indexing_is_limited_per_hour(browser: TestClient, auth_settings: Settings) -> None:  # noqa: F811
    settings = _limited(auth_settings, rate_limit_indexing_per_hour=2)
    app.dependency_overrides[get_settings] = lambda: settings
    sign_in(browser, "code-ada")
    repo_id = index(browser)["repository"]["id"]
    assert browser.post(f"/api/repositories/{repo_id}/reindex").status_code == 202
    limited = browser.post(f"/api/repositories/{repo_id}/reindex")
    assert limited.status_code == 429 and "this hour" in limited.json()["detail"]["message"]


def test_each_account_keeps_a_limited_number_of_repositories(
    browser: TestClient,  # noqa: F811
    auth_settings: Settings,  # noqa: F811
) -> None:
    settings = auth_settings.model_copy(update={"max_repositories_per_user": 1})
    app.dependency_overrides[get_settings] = lambda: settings
    sign_in(browser, "code-ada")
    index(browser)
    second = browser.post("/api/repositories", json={"url": "https://github.com/acme/other"})
    assert second.status_code == 403 and second.json()["detail"]["code"] == "repository_limit"
    # Re-indexing the one already kept is still allowed.
    assert browser.post("/api/repositories", json={"url": REPO_URL}).status_code == 202


def test_one_change_report_at_a_time(
    browser: TestClient,  # noqa: F811
    auth_settings: Settings,  # noqa: F811
    limiter: MemoryRateLimiter,
) -> None:
    settings = _limited(auth_settings)
    app.dependency_overrides[get_settings] = lambda: settings
    sign_in(browser, "code-ada")
    repo_id = index(browser)["repository"]["id"]
    user = browser.get("/api/auth/me").json()["user"]["login"]
    assert user == "ada"
    # Another report of ada's is running.
    from sqlalchemy import select

    from app.db.models import User
    from app.db.session import get_db

    db = next(app.dependency_overrides[get_db]())
    ada = db.scalars(select(User).where(User.login == "ada")).one()
    assert limiter.acquire("change_report", f"user:{ada.id}", ttl_seconds=60)

    busy = browser.post(f"/api/repositories/{repo_id}/changes", json={"pull_request": 1})

    assert busy.status_code == 429 and busy.json()["detail"]["code"] == "busy"


def test_sign_ins_are_limited_per_ip_address(browser: TestClient, auth_settings: Settings) -> None:  # noqa: F811
    settings = _limited(auth_settings, rate_limit_sign_ins_per_minute=3)
    app.dependency_overrides[get_settings] = lambda: settings
    codes = [browser.get("/api/auth/github/login", follow_redirects=False).status_code for _ in range(4)]
    assert codes == [302, 302, 302, 429]


def test_every_request_counts_toward_a_per_minute_ceiling(
    browser: TestClient,  # noqa: F811
    auth_settings: Settings,  # noqa: F811
) -> None:
    settings = _limited(auth_settings, rate_limit_requests_per_minute=5)
    app.dependency_overrides[get_settings] = lambda: settings
    codes = [browser.get("/api/repositories").status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]
    assert browser.get("/health").status_code == 200  # health checks are never limited


def test_local_mode_has_no_limits(client: TestClient, settings: Settings) -> None:
    assert not settings.limits_enabled
    for _ in range(30):
        assert client.post("/api/repositories", json={"url": REPO_URL}).status_code == 202


def test_windows_reset() -> None:
    limiter = MemoryRateLimiter()
    clock = [1_000.0]
    limiter.now = lambda: clock[0]
    limit = Limit("questions", 2, 60)
    limiter.hit(limit, "u")
    limiter.hit(limit, "u")
    with pytest.raises(RateLimited) as exc:
        limiter.hit(limit, "u")
    assert exc.value.retry_after == 20  # the window ends at 1,020
    clock[0] = 1_021.0
    limiter.hit(limit, "u")


def test_limits_fail_open_when_redis_is_down() -> None:
    limiter = RedisRateLimiter("redis://127.0.0.1:1/0")
    started = time.monotonic()
    limiter.hit(Limit("questions", 1, 60), "u")
    limiter.hit(Limit("questions", 1, 60), "u")  # not enforced, and not an error
    assert limiter.acquire("change_report", "u", 60) is True
    assert time.monotonic() - started < 5
