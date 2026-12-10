"""The GitHub App: register it (admins, once per server), connect the GitHub accounts and
organizations it is installed on, and add their repositories, private ones included.

Browser round trips (register, connect, callback) redirect back to the frontend with
`?github_app=<outcome>`; JSON endpoints serve the frontend's repository picker.
"""

import html
import json
import logging
import secrets
from collections.abc import Iterator
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_viewer, ip_limit, rate_limit, require_user, set_cookie
from app.api.routes.repositories import check_repository_cap, repo_out, start_indexing
from app.api.schemas import IndexingAccepted, JobOut
from app.auth.service import Viewer
from app.core.config import Settings, get_settings
from app.core.providers import get_installation_tokens
from app.db.models import Repository
from app.db.session import get_db
from app.github_app.api import WEB, GitHubAppApi, GitHubAppError
from app.github_app.crypto import SecretBox, SecretBoxError
from app.github_app.service import (
    AppNotConfigured,
    InstallationTokens,
    InstallationUnavailable,
    app_secrets,
    can_access,
    current_app,
    grant_access,
    store_app,
    user_installations,
)
from app.worker.dispatch import JobDispatcher, get_job_dispatcher

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/github-app", tags=["github-app"])

STATE_COOKIE = "codemind_app_state"
STATE_MAX_AGE = 1800  # seconds: creating and installing the App takes a few pages on GitHub
# What the App may ever do. Reads only; installation tokens are narrowed further (api.READ_PERMISSIONS).
APP_PERMISSIONS = {"contents": "read", "metadata": "read", "pull_requests": "read"}


class InstallationOut(BaseModel):
    id: int
    account_login: str
    account_type: str
    manage_url: str


class AppStatusOut(BaseModel):
    enabled: bool = Field(description="Sign-in and DATA_ENCRYPTION_KEY are set, so the App can be used")
    configured: bool = Field(description="An App has been registered on this server")
    can_register: bool = Field(description="The viewer may register the App (an admin)")
    app_slug: str | None = None
    install_url: str | None = None
    installations: list[InstallationOut] = []
    private_chat: bool = Field(description="Questions about private code are answered (by a local model)")
    private_semantic: bool = Field(description="Private code is embedded (by a local model)")


class RepositoryChoiceOut(BaseModel):
    installation_id: int
    account_login: str
    full_name: str
    private: bool
    added: bool


class RepositoryChoicesOut(BaseModel):
    repositories: list[RepositoryChoiceOut]
    problems: list[str] = []


class AddRepositoryRequest(BaseModel):
    installation_id: int
    full_name: str = Field(min_length=3, max_length=255, pattern=r"^[\w.-]+/[\w.-]+$")


def get_app_api() -> Iterator[GitHubAppApi]:
    api = GitHubAppApi()
    try:
        yield api
    finally:
        api.close()


def _box(settings: Settings) -> SecretBox:
    if not settings.github_app_enabled:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "The GitHub App needs sign-in (GITHUB_CLIENT_ID) and DATA_ENCRYPTION_KEY on this server.",
        )
    return SecretBox(settings.data_encryption_key)


def _tokens(tokens: InstallationTokens | None) -> InstallationTokens:
    if tokens is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The GitHub App is not enabled on this server.")
    return tokens


def _api_url(settings: Settings, path: str) -> str:
    return f"{settings.public_api_url.rstrip('/')}/api/github-app/{path}"


def _back(settings: Settings, outcome: str, problem: str | None = None) -> RedirectResponse:
    query = {"github_app": outcome, **({"github_app_error": problem} if problem else {})}
    response = RedirectResponse(f"{settings.frontend_url}/?{urlencode(query)}", 302)
    response.delete_cookie(STATE_COOKIE, path="/")
    return response


def _state_ok(request: Request, state: str) -> bool:
    expected = request.cookies.get(STATE_COOKIE)
    return bool(state and expected and secrets.compare_digest(state, expected))


def _manage_url(account_login: str, account_type: str, installation_id: int) -> str:
    if account_type == "Organization":
        return f"{WEB}/organizations/{account_login}/settings/installations/{installation_id}"
    return f"{WEB}/settings/installations/{installation_id}"


@router.get("/status", response_model=AppStatusOut)
def app_status(
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
    settings: Settings = Depends(get_settings),
) -> AppStatusOut:
    app_row = current_app(db) if settings.github_app_enabled else None
    out = AppStatusOut(
        enabled=settings.github_app_enabled,
        configured=app_row is not None,
        can_register=settings.github_app_enabled and viewer.admin,
        private_chat=settings.chat_is_local,
        private_semantic=settings.embeddings_are_local,
    )
    if app_row is not None:
        out.app_slug = app_row.slug
        out.install_url = f"{WEB}/apps/{app_row.slug}/installations/new"
        if viewer.user is not None:
            out.installations = [
                InstallationOut(
                    id=i.id,
                    account_login=i.account_login,
                    account_type=i.account_type,
                    manage_url=_manage_url(i.account_login, i.account_type, i.id),
                )
                for i in user_installations(db, viewer.user)
            ]
    return out


@router.get("/register", response_class=HTMLResponse)
def register(
    viewer: Viewer = Depends(get_viewer), settings: Settings = Depends(get_settings)
) -> HTMLResponse:
    """Creates the App on GitHub from a manifest: a form the browser posts to GitHub, where the
    admin confirms (and may rename) it. GitHub then returns to `/created` with a one-time code."""
    _box(settings)
    if not viewer.admin or viewer.user is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only an admin (ADMIN_GITHUB_LOGINS) can register the App."
        )
    manifest = {
        "name": f"CodeMind-{viewer.user.login}"[:34],
        "url": settings.frontend_url,
        "redirect_url": _api_url(settings, "created"),
        "callback_urls": [_api_url(settings, "callback")],
        "request_oauth_on_install": True,
        # Installable on any account or organization the installer administers. Installing grants
        # nothing in CodeMind by itself: access is linked only for the signed-in GitHub account
        # GitHub confirms can use the installation.
        "public": True,
        "default_permissions": APP_PERMISSIONS,
        "default_events": [],
    }
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(16)
    action = f"{WEB}/settings/apps/new?{urlencode({'state': state})}"
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Create the CodeMind GitHub App</title></head>
<body style="font-family: system-ui, sans-serif; max-width: 34rem; margin: 4rem auto; line-height: 1.5">
<h1>Create the CodeMind GitHub App</h1>
<p>GitHub will ask you to confirm a new App with <strong>read-only</strong> access to code,
metadata and pull requests. You can rename it there.</p>
<form id="manifest" method="post" action="{html.escape(action)}">
<input type="hidden" name="manifest" value="{html.escape(json.dumps(manifest))}">
<button type="submit">Continue to GitHub</button>
</form>
<script nonce="{nonce}">document.getElementById("manifest").submit()</script>
</body></html>"""
    response = HTMLResponse(page)
    # Only this page's own script may run, and its form may only post to GitHub.
    response.headers["Content-Security-Policy"] = (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
        f"form-action {WEB}; frame-ancestors 'none'; base-uri 'none'"
    )
    set_cookie(response, STATE_COOKIE, state, settings, STATE_MAX_AGE)
    return response


@router.get("/created", dependencies=[Depends(ip_limit("sign_ins"))])
def created(
    request: Request,
    code: str = "",
    state: str = "",
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
    settings: Settings = Depends(get_settings),
    api: GitHubAppApi = Depends(get_app_api),
) -> RedirectResponse:
    box = _box(settings)
    if not viewer.admin or viewer.user is None:
        return _back(settings, "error", "Only an admin can register the App.")
    if not code or not _state_ok(request, state):
        return _back(settings, "error", "Creating the App expired or came from another browser. Try again.")
    try:
        creds = api.convert_manifest(code)
    except GitHubAppError as exc:
        logger.warning("GitHub App manifest conversion failed: %s", exc)
        return _back(settings, "error", f"GitHub did not create the App: {exc}")
    store_app(db, box, creds)
    db.commit()
    logger.info("Registered GitHub App %s (id %s) for %s", creds.slug, creds.id, creds.owner_login)
    # Straight on to installing it; GitHub returns to `/callback` afterwards.
    response = RedirectResponse(f"{WEB}/apps/{creds.slug}/installations/new", 302)
    response.delete_cookie(STATE_COOKIE, path="/")
    return response


@router.get("/connect", dependencies=[Depends(ip_limit("sign_ins"))])
def connect(
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """Link installations made elsewhere (e.g. an organization admin installed the App) to the
    signed-in user: GitHub reports which ones their account can access."""
    box = _box(settings)
    if viewer.user is None:
        return _back(settings, "error", "Sign in with GitHub first.")
    try:
        app = app_secrets(db, box)
    except (AppNotConfigured, SecretBoxError) as exc:
        return _back(settings, "error", str(exc))
    state = secrets.token_urlsafe(24)
    target = GitHubAppApi.authorize_url(
        app.client_id, state=state, redirect_uri=_api_url(settings, "callback")
    )
    response = RedirectResponse(target, 302)
    set_cookie(response, STATE_COOKIE, state, settings, STATE_MAX_AGE)
    return response


@router.get("/callback", dependencies=[Depends(ip_limit("sign_ins"))])
def callback(
    request: Request,
    code: str = "",
    state: str = "",
    installation_id: int | None = None,
    error: str = "",
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
    settings: Settings = Depends(get_settings),
    api: GitHubAppApi = Depends(get_app_api),
) -> RedirectResponse:
    """After installing (or `/connect`): GitHub authorizes the person as the App. Access is
    linked only if that GitHub account is the one signed in to CodeMind, and only to the
    installations GitHub says it can access, so neither a forged callback nor someone else's
    code can link installations to the wrong user."""
    box = _box(settings)
    if error:
        return _back(settings, "error", "Connecting GitHub was cancelled.")
    if viewer.user is None:
        return _back(settings, "error", "Sign in with GitHub first, then connect again.")
    # The install flow starts on github.com (no state of ours); `/connect` always sets one.
    if not code or (installation_id is None and not _state_ok(request, state)):
        return _back(settings, "error", "Connecting expired or came from another browser. Try again.")
    try:
        app = app_secrets(db, box)
        identity, installations = api.user_installations(
            client_id=app.client_id,
            client_secret=app.client_secret,
            code=code,
            redirect_uri=_api_url(settings, "callback"),
        )
    except (AppNotConfigured, SecretBoxError, GitHubAppError) as exc:
        logger.warning("Connecting the GitHub App failed: %s", exc)
        return _back(settings, "error", str(exc))
    if identity.id != viewer.user.github_id:
        return _back(
            settings,
            "error",
            f"You authorized GitHub as {identity.login}, but are signed in to CodeMind as "
            f"{viewer.user.login}. Sign in as {identity.login} or switch GitHub accounts.",
        )
    granted = grant_access(db, viewer.user, installations)
    db.commit()
    logger.info("Linked %d GitHub App installation(s) to %s", len(granted), viewer.user.login)
    return _back(settings, "connected" if granted else "none")


@router.get("/repositories", response_model=RepositoryChoicesOut)
def repositories(
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(require_user),
    settings: Settings = Depends(get_settings),
    tokens: InstallationTokens | None = Depends(get_installation_tokens),
) -> RepositoryChoicesOut:
    """Repositories the user's installations can read, for the picker."""
    _box(settings)
    tokens = _tokens(tokens)
    assert viewer.user is not None
    owned = {
        name
        for name in db.scalars(
            select(Repository.full_name).where(Repository.owner_id == viewer.user.id)
        ).all()
    }
    out = RepositoryChoicesOut(repositories=[])
    for inst in user_installations(db, viewer.user):
        try:
            listed = tokens.api.repositories(tokens.token(db, inst.id))
        except (InstallationUnavailable, AppNotConfigured, SecretBoxError, GitHubAppError) as exc:
            out.problems.append(f"{inst.account_login}: {exc}")
            continue
        out.repositories.extend(
            RepositoryChoiceOut(
                installation_id=inst.id,
                account_login=inst.account_login,
                full_name=r.full_name,
                private=r.private,
                added=r.full_name.lower() in owned,
            )
            for r in listed
        )
    return out


@router.post(
    "/repositories",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=IndexingAccepted,
    dependencies=[Depends(rate_limit("indexing"))],
)
def add_repository(
    request: AddRepositoryRequest,
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(require_user),
    settings: Settings = Depends(get_settings),
    dispatcher: JobDispatcher = Depends(get_job_dispatcher),
    tokens: InstallationTokens | None = Depends(get_installation_tokens),
) -> IndexingAccepted:
    """Add (or re-index) a repository read through an installation the user can access."""
    _box(settings)
    tokens = _tokens(tokens)
    assert viewer.user is not None
    if not can_access(db, viewer.user, request.installation_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such GitHub App installation for your account.")
    try:
        listed = tokens.api.repositories(tokens.token(db, request.installation_id))
    except (InstallationUnavailable, AppNotConfigured, SecretBoxError, GitHubAppError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    wanted = request.full_name.lower()
    remote = next((r for r in listed if r.full_name.lower() == wanted), None)
    if remote is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"The GitHub App cannot read {request.full_name}. Add it to the installation on GitHub.",
        )
    repo = db.scalars(
        select(Repository).where(Repository.owner_id == viewer.user.id, Repository.full_name == wanted)
    ).first()
    if repo is None:
        check_repository_cap(db, viewer, settings)
        repo = Repository(
            owner_id=viewer.user.id,
            full_name=wanted,
            name=wanted.split("/", 1)[1],
            source_url=remote.html_url,
        )
        db.add(repo)
    repo.private, repo.installation_id = remote.private, request.installation_id
    db.commit()
    job = start_indexing(db, repo, dispatcher)
    return IndexingAccepted(repository=repo_out(db, repo, viewer, settings), job=JobOut.model_validate(job))
