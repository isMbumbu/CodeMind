"""Request-scoped identity: who is asking, read from cookies."""

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.auth.github import GitHubOAuth, HttpGitHubOAuth
from app.auth.service import Viewer, hash_ip, new_token, user_for_token
from app.core.config import Settings, get_settings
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
        name, value, max_age=max_age, httponly=True, samesite="lax", secure=settings.cookie_secure, path="/"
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
    ip = request.client.host if request.client else None
    admin = user is not None and user.login.lower() in {a.lower() for a in settings.admin_github_logins}
    return Viewer(user=user, visitor_id=visitor_id, ip_hash=hash_ip(ip, settings.session_secret), admin=admin)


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
