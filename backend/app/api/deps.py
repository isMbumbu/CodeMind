"""Request-scoped identity: who is asking, read from cookies."""

import math
from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.auth.github import GitHubOAuth, HttpGitHubOAuth
from app.auth.service import Viewer, hash_ip, hash_token, new_token, user_for_token
from app.core.config import Settings, get_settings
from app.core.providers import get_rate_limiter
from app.core.ratelimit import Limit, RateLimited, RateLimiter
from app.core.security import client_ip
from app.db.models import Repository
from app.db.session import get_db

SESSION_COOKIE = "cm_session"
VISITOR_COOKIE = "cm_visitor"
STATE_COOKIE = "cm_oauth_state"
VISITOR_MAX_AGE = 400 * 24 * 3600  # browsers cap cookie lifetime at about 400 days


def set_cookie(response: Response, name: str, value: str, settings: Settings, max_age: int) -> None:
    # HttpOnly: scripts cannot read it. SameSite=Lax: not sent on cross-site sub-requests, which
    # blocks CSRF on the API's POST endpoints while keeping top-level OAuth redirects working.
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        samesite=settings.cookie_samesite,
        secure=settings.cookie_secure,
        path="/",
    )


def get_github_oauth(settings: Settings = Depends(get_settings)) -> GitHubOAuth:
    return HttpGitHubOAuth(settings.github_client_id, settings.github_client_secret)


def get_viewer(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Viewer:
    if not settings.auth_enabled:
        return Viewer(user=None, visitor_id=None, ip_hash=None, local=True)
    user = user_for_token(db, request.cookies.get(SESSION_COOKIE))
    visitor_id = request.cookies.get(VISITOR_COOKIE)
    if user is None and not visitor_id:
        visitor_id = new_token()
        set_cookie(response, VISITOR_COOKIE, visitor_id, settings, VISITOR_MAX_AGE)
    ip = request_ip(request, settings)
    admin = user is not None and settings.is_admin(user.github_id, user.login)
    return Viewer(user=user, visitor_id=visitor_id, ip_hash=hash_ip(ip, settings.session_secret), admin=admin)


def request_ip(request: Request, settings: Settings) -> str | None:
    peer = request.client.host if request.client else None
    return client_ip(peer, request.headers.get("x-forwarded-for"), settings.trusted_proxies)


def _too_many(exc: RateLimited) -> HTTPException:
    minutes = math.ceil(exc.retry_after / 60)
    wait = f"{exc.retry_after} seconds" if exc.retry_after < 120 else f"{minutes} minutes"
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        {
            "code": "rate_limited",
            "message": f"Too many {LIMIT_NOUNS.get(exc.limit.name, 'requests')}. Try again in {wait}.",
        },
        headers={"Retry-After": str(exc.retry_after)},
    )


LIMIT_NOUNS = {
    "requests": "requests",
    "sign_ins": "sign-in attempts",
    "questions": "questions in a short time",
    "indexing": "repositories indexed this hour",
    "change_reports": "change reports this hour",
}


def _limit(settings: Settings, name: str) -> Limit:
    return {
        "requests": Limit("requests", settings.rate_limit_requests_per_minute, 60),
        "sign_ins": Limit("sign_ins", settings.rate_limit_sign_ins_per_minute, 60),
        "questions": Limit("questions", settings.rate_limit_questions_per_minute, 60),
        "indexing": Limit("indexing", settings.rate_limit_indexing_per_hour, 3600),
        "change_reports": Limit("change_reports", settings.rate_limit_change_reports_per_hour, 3600),
    }[name]


def rate_limit(name: str) -> Callable[..., None]:
    """Dependency: count this request against the viewer's `name` limit (admins are exempt)."""

    def check(
        viewer: Viewer = Depends(get_viewer),
        settings: Settings = Depends(get_settings),
        limiter: RateLimiter = Depends(get_rate_limiter),
    ) -> None:
        if not settings.limits_enabled or viewer.admin or viewer.local:
            return
        try:
            limiter.hit(_limit(settings, name), viewer.subject)
        except RateLimited as exc:
            raise _too_many(exc) from exc

    return check


def request_limit(
    request: Request,
    settings: Settings = Depends(get_settings),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> None:
    """Every API request, per session (or IP address for visitors). Resolved without the database,
    so a flood is refused before it costs a query."""
    if not settings.limits_enabled:
        return
    token = request.cookies.get(SESSION_COOKIE)
    subject = (
        f"session:{hash_token(token)}"
        if token
        else f"ip:{hash_ip(request_ip(request, settings), settings.session_secret)}"
    )
    try:
        limiter.hit(_limit(settings, "requests"), subject)
    except RateLimited as exc:
        raise _too_many(exc) from exc


def ip_limit(name: str) -> Callable[..., None]:
    """Dependency for requests made before anyone is signed in (sign-in itself): per IP address."""

    def check(
        request: Request,
        settings: Settings = Depends(get_settings),
        limiter: RateLimiter = Depends(get_rate_limiter),
    ) -> None:
        if not settings.limits_enabled:
            return
        subject = f"ip:{hash_ip(request_ip(request, settings), settings.session_secret)}"
        try:
            limiter.hit(_limit(settings, name), subject)
        except RateLimited as exc:
            raise _too_many(exc) from exc

    return check


def require_user(viewer: Viewer = Depends(get_viewer)) -> Viewer:
    if viewer.plan == "anonymous":
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            {
                "code": "login_required",
                "message": "Sign in with GitHub to index repositories or analyse pull requests.",
            },
        )
    return viewer


def readable_repository(db: Session, viewer: Viewer, repository_id: object) -> Repository:
    """The repository if the viewer may read it. Someone else's repository is reported as not
    found (404, not 403), so its existence is not revealed."""
    repo = db.get(Repository, repository_id)
    if repo is None or not viewer.can_read(repo):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found.")
    return repo
