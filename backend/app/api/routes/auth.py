import logging
import secrets
from datetime import datetime
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import (
    SESSION_COOKIE,
    STATE_COOKIE,
    get_github_oauth,
    get_viewer,
    ip_limit,
    set_cookie,
)
from app.auth.github import GitHubAuthError, GitHubOAuth
from app.auth.service import Viewer, create_session, end_session, quota_status, upsert_user
from app.core.config import Settings, get_settings
from app.db.session import get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

STATE_MAX_AGE = 600  # seconds to complete the GitHub round trip


class UserOut(BaseModel):
    login: str
    name: str | None
    avatar_url: str | None


class UsageOut(BaseModel):
    plan: Literal["local", "anonymous", "user"]
    used: int
    limit: int | None
    remaining: int | None
    resets_at: datetime | None


class MeOut(BaseModel):
    auth_enabled: bool
    user: UserOut | None
    usage: UsageOut
    can_index: bool
    is_admin: bool = False


def _callback_url(settings: Settings) -> str:
    return f"{settings.public_api_url.rstrip('/')}/api/auth/github/callback"


@router.get("/me", response_model=MeOut)
def me(
    viewer: Viewer = Depends(get_viewer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MeOut:
    usage = quota_status(db, viewer, settings)
    return MeOut(
        auth_enabled=settings.auth_enabled,
        user=UserOut(login=viewer.user.login, name=viewer.user.name, avatar_url=viewer.user.avatar_url)
        if viewer.user
        else None,
        usage=UsageOut(
            plan=usage.plan,
            used=usage.used,
            limit=usage.limit,
            remaining=usage.remaining,
            resets_at=usage.resets_at,
        ),
        can_index=viewer.plan != "anonymous",
        is_admin=viewer.admin,
    )


@router.get("/github/login", dependencies=[Depends(ip_limit("sign_ins"))])
def github_login(
    settings: Settings = Depends(get_settings), github: GitHubOAuth = Depends(get_github_oauth)
) -> RedirectResponse:
    if not settings.auth_enabled:
        # A stale page can still show a sign-in button: send the browser back with an explanation
        # instead of leaving it on a raw API error.
        problem = "Sign-in is not set up on this server yet (GITHUB_CLIENT_ID is empty)."
        return RedirectResponse(f"{settings.frontend_url}/?{urlencode({'auth_error': problem})}", 302)
    # `state` ties the callback to this browser: a callback whose state does not match the
    # cookie set here (login CSRF) is refused.
    state = secrets.token_urlsafe(24)
    response = RedirectResponse(github.authorize_url(state=state, redirect_uri=_callback_url(settings)), 302)
    set_cookie(response, STATE_COOKIE, state, settings, STATE_MAX_AGE)
    return response


@router.get("/github/callback", dependencies=[Depends(ip_limit("sign_ins"))])
def github_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    github: GitHubOAuth = Depends(get_github_oauth),
) -> RedirectResponse:
    if not settings.auth_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sign-in is not configured on this server.")

    def back(problem: str | None = None) -> RedirectResponse:
        target = settings.frontend_url + (f"/?{urlencode({'auth_error': problem})}" if problem else "/")
        response = RedirectResponse(target, 302)
        response.delete_cookie(STATE_COOKIE, path="/")
        return response

    expected = request.cookies.get(STATE_COOKIE)
    if error:  # e.g. the person clicked "Cancel" on GitHub
        return back("Sign-in was cancelled.")
    if not code or not expected or not secrets.compare_digest(state, expected):
        return back("Sign-in expired or came from another browser. Please try again.")
    try:
        profile = github.user_for_code(code=code, redirect_uri=_callback_url(settings))
    except GitHubAuthError as exc:
        logger.warning("GitHub sign-in failed: %s", exc)
        return back(str(exc))
    user = upsert_user(db, profile)
    token = create_session(db, user, settings)
    db.commit()
    logger.info("Signed in %s", user.login)
    response = back()
    set_cookie(response, SESSION_COOKIE, token, settings, settings.session_days * 24 * 3600)
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    end_session(db, request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
