"""Sessions, the identity of whoever is asking, and question quotas.

Pure domain logic over the database: no FastAPI here, so every rule is unit-tested directly.
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth.github import GitHubUser
from app.core.config import Settings
from app.db.models import QuestionUsage, Repository, User, UserSession, utcnow

DAY = timedelta(days=1)

Plan = Literal["local", "anonymous", "user"]


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_ip(ip: str | None, secret: str) -> str | None:
    """Keyed hash: usage rows never hold raw IP addresses, and the hash cannot be reversed by
    trying every address without the secret."""
    if not ip:
        return None
    return hmac.new(secret.encode(), ip.encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- users and sessions


def upsert_user(db: Session, profile: GitHubUser) -> User:
    """Find the user by GitHub id (stable across renames) and refresh their public profile."""
    user = db.scalars(select(User).where(User.github_id == profile.id)).first()
    if user is None:
        user = User(github_id=profile.id, login=profile.login)
        db.add(user)
    user.login, user.name, user.avatar_url = profile.login, profile.name, profile.avatar_url
    user.last_login_at = utcnow()
    db.flush()
    return user


def create_session(db: Session, user: User, settings: Settings) -> str:
    """Start a session and return its token (for the cookie). Only the hash is stored."""
    token = new_token()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=utcnow() + timedelta(days=settings.session_days),
        )
    )
    return token


def user_for_token(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    session = db.scalars(select(UserSession).where(UserSession.token_hash == hash_token(token))).first()
    if session is None:
        return None
    if _aware(session.expires_at) <= utcnow():
        db.delete(session)
        db.commit()
        return None
    return session.user


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))
        db.commit()


# ---------------------------------------------------------------- who is asking


@dataclass(frozen=True)
class Viewer:
    """Whoever sent the request. In local mode (sign-in not configured) there is one implicit
    user who can do everything, so a self-hosted instance works without GitHub."""

    user: User | None
    visitor_id: str | None
    ip_hash: str | None
    local: bool = False
    # A signed-in user listed in ADMIN_GITHUB_LOGINS (the owner): unlimited questions, and may
    # manage demo repositories.
    admin: bool = False

    @property
    def plan(self) -> Plan:
        return "local" if self.local else "user" if self.user else "anonymous"

    def can_read(self, repo: Repository) -> bool:
        """Its owner, anyone for a demo (an admin's explicit choice), admins for repositories without
        an owner (made in local mode, before sign-in) so they can publish or delete them. Nothing is
        public just because it has no owner."""
        if self.local or repo.demo:
            return True
        if self.user is None:
            return False
        return repo.owner_id == self.user.id or (repo.owner_id is None and self.admin)

    def can_manage(self, repo: Repository) -> bool:
        if self.local:
            return True
        if self.user is None:
            return False
        if repo.owner_id is None or repo.demo:  # demos and ownerless repositories: admins only
            return self.admin
        return repo.owner_id == self.user.id

    @property
    def subject(self) -> str:
        """Who rate limits count against: the user, else the (hashed) IP address."""
        if self.user is not None:
            return f"user:{self.user.id}"
        return f"ip:{self.ip_hash or self.visitor_id or 'unknown'}"


# ---------------------------------------------------------------- quotas


@dataclass(frozen=True)
class QuotaStatus:
    plan: Plan
    used: int
    limit: int | None  # None: unlimited (local mode)
    resets_at: datetime | None  # for daily quotas: when the oldest counted question expires

    @property
    def remaining(self) -> int | None:
        return None if self.limit is None else max(self.limit - self.used, 0)


class QuotaExceeded(Exception):
    def __init__(self, code: Literal["login_required", "daily_limit"], message: str, status: QuotaStatus):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def quota_status(db: Session, viewer: Viewer, settings: Settings) -> QuotaStatus:
    if viewer.local:
        return QuotaStatus("local", 0, None, None)
    if viewer.user is not None:
        since = utcnow() - DAY
        used, oldest = db.execute(
            select(func.count(), func.min(QuestionUsage.created_at)).where(
                QuestionUsage.user_id == viewer.user.id, QuestionUsage.created_at > since
            )
        ).one()
        if viewer.admin:  # counted for the record, never limited
            return QuotaStatus("user", int(used), None, None)
        resets = _aware(oldest) + DAY if oldest is not None else None
        return QuotaStatus("user", int(used), settings.user_daily_questions, resets)
    used = 0
    if viewer.visitor_id:
        used = (
            db.scalar(
                select(func.count()).where(
                    QuestionUsage.user_id.is_(None), QuestionUsage.visitor_id == viewer.visitor_id
                )
            )
            or 0
        )
    return QuotaStatus("anonymous", int(used), settings.anon_free_questions, None)


def reserve_question(db: Session, viewer: Viewer, settings: Settings) -> uuid.UUID | None:
    """Count a question before it is answered; `release` gives it back if answering fails.

    Raises QuotaExceeded when the viewer has none left. Returns the usage row id, or None in
    local mode (nothing is counted).
    """
    if viewer.local:
        return None
    if viewer.user is not None and not viewer.admin:
        # Serialize a user's concurrent questions (PostgreSQL row lock) so two requests at the
        # limit cannot both pass the check.
        db.scalars(select(User).where(User.id == viewer.user.id).with_for_update()).first()
    status = quota_status(db, viewer, settings)
    if status.remaining == 0:
        db.rollback()
        if status.plan == "user":
            raise QuotaExceeded(
                "daily_limit",
                f"You've used today's {_questions(status.limit, free=False)}."
                " More become available as each one is 24 hours old.",
                status,
            )
        raise QuotaExceeded(
            "login_required",
            f"You've used your {_questions(status.limit)}. Sign in with GitHub to keep asking.",
            status,
        )
    if viewer.user is None and viewer.ip_hash and settings.anon_questions_per_ip_per_day > 0:
        from_ip = (
            db.scalar(
                select(func.count()).where(
                    QuestionUsage.user_id.is_(None),
                    QuestionUsage.ip_hash == viewer.ip_hash,
                    QuestionUsage.created_at > utcnow() - DAY,
                )
            )
            or 0
        )
        if from_ip >= settings.anon_questions_per_ip_per_day:
            db.rollback()
            raise QuotaExceeded(
                "login_required",
                "Free questions from this network are used up for today. Sign in with GitHub to keep asking.",
                status,
            )
    usage = QuestionUsage(
        user_id=viewer.user.id if viewer.user else None,
        visitor_id=None if viewer.user else viewer.visitor_id,
        ip_hash=viewer.ip_hash,
    )
    db.add(usage)
    db.commit()
    return usage.id


def release_question(db: Session, usage_id: uuid.UUID | None) -> None:
    """The question could not be answered (provider error): it does not count."""
    if usage_id is not None:
        db.rollback()
        db.execute(delete(QuestionUsage).where(QuestionUsage.id == usage_id))
        db.commit()


def _questions(count: int | None, *, free: bool = True) -> str:
    kind = "free " if free else ""
    return f"{count} {kind}question" if count == 1 else f"{count} {kind}questions"


def _aware(value: datetime) -> datetime:
    # SQLite returns naive datetimes; everything is stored in UTC.
    return value if value.tzinfo is not None else value.replace(tzinfo=utcnow().tzinfo)
