"""The GitHub App's state and rules: who may read which installation, and short-lived tokens.

Access is granted per CodeMind user: GitHub must confirm (through an OAuth round trip as the App,
for the same GitHub account the user signed in with) that the user can access an installation.
Installation tokens are minted on demand, cached in memory until shortly before they expire, and
never written anywhere.
"""

import threading
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import GitHubApp, GitHubInstallation, InstallationAccess, Repository, User, utcnow
from app.github_app.api import AppCredentials, GitHubAppApi, GitHubAppError, Installation
from app.github_app.crypto import SecretBox

TOKEN_MARGIN = 300  # seconds: never hand out a token that expires within 5 minutes


class AppNotConfigured(Exception):
    """No GitHub App has been registered on this server."""


class InstallationUnavailable(Exception):
    """The installation was removed, or no longer covers the repository."""


@dataclass(frozen=True)
class AppSecrets:
    id: int
    slug: str
    client_id: str
    client_secret: str
    pem: str


def current_app(db: Session) -> GitHubApp | None:
    return db.scalars(select(GitHubApp).order_by(GitHubApp.created_at.desc())).first()


def store_app(db: Session, box: SecretBox, creds: AppCredentials) -> GitHubApp:
    row = db.get(GitHubApp, creds.id) or GitHubApp(id=creds.id)
    row.slug, row.owner_login, row.html_url, row.client_id = (
        creds.slug,
        creds.owner_login,
        creds.html_url,
        creds.client_id,
    )
    row.client_secret_enc = box.encrypt(creds.client_secret)
    row.private_key_enc = box.encrypt(creds.pem)
    row.webhook_secret_enc = box.encrypt(creds.webhook_secret) if creds.webhook_secret else None
    db.add(row)
    db.flush()
    return row


def app_secrets(db: Session, box: SecretBox) -> AppSecrets:
    row = current_app(db)
    if row is None:
        raise AppNotConfigured("The GitHub App is not set up on this server.")
    return AppSecrets(
        row.id, row.slug, row.client_id, box.decrypt(row.client_secret_enc), box.decrypt(row.private_key_enc)
    )


def grant_access(db: Session, user: User, installations: list[Installation]) -> list[GitHubInstallation]:
    """Record the installations GitHub confirmed `user` can access, replacing what was recorded
    before (access GitHub no longer confirms is removed)."""
    granted = []
    for inst in installations:
        row = db.get(GitHubInstallation, inst.id)
        if row is None:
            row = GitHubInstallation(id=inst.id)
            db.add(row)
        row.account_login, row.account_type, row.updated_at = inst.account_login, inst.account_type, utcnow()
        granted.append(row)
    db.flush()
    keep = {inst.id for inst in installations}
    for access in db.scalars(select(InstallationAccess).where(InstallationAccess.user_id == user.id)).all():
        if access.installation_id not in keep:
            db.delete(access)
    for inst_id in keep:
        existing = db.get(InstallationAccess, (user.id, inst_id))
        if existing is None:
            db.add(InstallationAccess(user_id=user.id, installation_id=inst_id))
        else:
            existing.verified_at = utcnow()
    db.flush()
    return granted


def user_installations(db: Session, user: User) -> list[GitHubInstallation]:
    return list(
        db.scalars(
            select(GitHubInstallation)
            .join(InstallationAccess, InstallationAccess.installation_id == GitHubInstallation.id)
            .where(InstallationAccess.user_id == user.id)
            .order_by(GitHubInstallation.account_type.desc(), GitHubInstallation.account_login)
        ).all()
    )


def can_access(db: Session, user: User, installation_id: int) -> bool:
    return db.get(InstallationAccess, (user.id, installation_id)) is not None


class InstallationTokens:
    """Mints read-only installation tokens, caching each until shortly before it expires."""

    def __init__(self, api: GitHubAppApi, box: SecretBox) -> None:
        self.api, self.box = api, box
        self._cache: dict[int, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def token(self, db: Session, installation_id: int) -> str:
        with self._lock:
            cached = self._cache.get(installation_id)
            if cached and cached[1] - TOKEN_MARGIN > time.time():
                return cached[0]
        secrets = app_secrets(db, self.box)
        try:
            minted = self.api.installation_token(secrets.id, secrets.pem, installation_id)
        except GitHubAppError as exc:
            if exc.status == 404:
                raise InstallationUnavailable(
                    "The GitHub App is no longer installed there. Install it again to read this repository."
                ) from exc
            raise
        with self._lock:
            self._cache[installation_id] = (minted.token, minted.expires_at)
        return minted.token

    def for_repository(self, db: Session, repo: Repository) -> str | None:
        """A token to read `repo`, or None for public repositories (read anonymously)."""
        if repo.installation_id is None:
            if repo.private:
                raise InstallationUnavailable(
                    "This private repository's GitHub App installation was removed. Install the App again."
                )
            return None
        return self.token(db, repo.installation_id)
