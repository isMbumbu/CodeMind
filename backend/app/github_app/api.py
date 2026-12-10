"""GitHub's REST API as the GitHub App uses it. Only HTTP lives here: storage and policy are in
`service.py`, so tests can replace this class with a fake transport."""

import contextlib
import time
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode

import httpx
import jwt

API = "https://api.github.com"
WEB = "https://github.com"
MAX_PAGES = 10  # 1,000 repositories or installations per listing
# What an installation token may do: read code and pull requests. Narrower than the App's own
# permissions can ever become, so a later permission (e.g. writing PR comments) is never used for reads.
READ_PERMISSIONS = {"contents": "read", "metadata": "read", "pull_requests": "read"}


class GitHubAppError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class AppCredentials:
    """What GitHub returns once, when an App is created from a manifest."""

    id: int
    slug: str
    owner_login: str
    html_url: str
    client_id: str
    client_secret: str
    pem: str
    webhook_secret: str | None


@dataclass(frozen=True)
class Installation:
    id: int
    account_login: str
    account_type: str  # User | Organization


@dataclass(frozen=True)
class InstallationToken:
    token: str
    expires_at: float  # epoch seconds


@dataclass(frozen=True)
class InstallationRepository:
    full_name: str
    html_url: str
    private: bool
    default_branch: str


@dataclass(frozen=True)
class GitHubIdentity:
    id: int
    login: str


def app_jwt(app_id: int, pem: str, now: float | None = None) -> str:
    """The App's own short-lived credential (10 minutes at most; backdated for clock skew)."""
    issued = int(now if now is not None else time.time()) - 60
    return jwt.encode({"iat": issued, "exp": issued + 540, "iss": str(app_id)}, pem, algorithm="RS256")


class GitHubAppApi:
    def __init__(self, *, timeout: float = 15.0, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(
            timeout=timeout,
            transport=transport or httpx.HTTPTransport(retries=2),
            headers={"X-GitHub-Api-Version": "2022-11-28", "User-Agent": "CodeMind"},
        )

    def close(self) -> None:
        self._http.close()

    def _send(self, method: str, url: str, *, token: str | None = None, **kwargs: object) -> httpx.Response:
        headers = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = self._http.request(method, url, headers=headers, **kwargs)  # type: ignore[arg-type]
        except httpx.HTTPError as exc:
            raise GitHubAppError("Could not reach GitHub.") from exc
        if response.status_code >= 400:
            message = response.json().get("message", "") if _is_json(response) else ""
            raise GitHubAppError(message or f"GitHub answered {response.status_code}.", response.status_code)
        return response

    def _pages(self, url: str, key: str, token: str) -> list[dict]:  # type: ignore[type-arg]
        items: list[dict] = []  # type: ignore[type-arg]
        for page in range(1, MAX_PAGES + 1):
            batch = self._send("GET", url, token=token, params={"per_page": 100, "page": page}).json()[key]
            items.extend(batch)
            if len(batch) < 100:
                break
        return items

    # --- the App -----------------------------------------------------------------------------

    def convert_manifest(self, code: str) -> AppCredentials:
        data = self._send("POST", f"{API}/app-manifests/{code}/conversions").json()
        return AppCredentials(
            id=int(data["id"]),
            slug=data["slug"],
            owner_login=data["owner"]["login"],
            html_url=data["html_url"],
            client_id=data["client_id"],
            client_secret=data["client_secret"],
            pem=data["pem"],
            webhook_secret=data.get("webhook_secret"),
        )

    def installation(self, app_id: int, pem: str, installation_id: int) -> Installation:
        data = self._send(
            "GET", f"{API}/app/installations/{installation_id}", token=app_jwt(app_id, pem)
        ).json()
        return Installation(data["id"], data["account"]["login"], data["account"]["type"])

    def installation_token(self, app_id: int, pem: str, installation_id: int) -> InstallationToken:
        data = self._send(
            "POST",
            f"{API}/app/installations/{installation_id}/access_tokens",
            token=app_jwt(app_id, pem),
            json={"permissions": READ_PERMISSIONS},
        ).json()
        expires = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00")).timestamp()
        return InstallationToken(data["token"], expires)

    def repositories(self, installation_token: str) -> list[InstallationRepository]:
        return [
            InstallationRepository(r["full_name"], r["html_url"], bool(r["private"]), r["default_branch"])
            for r in self._pages(f"{API}/installation/repositories", "repositories", installation_token)
        ]

    # --- the person installing it (OAuth as the App; the user token is used once, then revoked) --

    @staticmethod
    def authorize_url(client_id: str, *, state: str, redirect_uri: str) -> str:
        query = urlencode({"client_id": client_id, "redirect_uri": redirect_uri, "state": state})
        return f"{WEB}/login/oauth/authorize?{query}"

    def user_installations(
        self, *, client_id: str, client_secret: str, code: str, redirect_uri: str
    ) -> tuple[GitHubIdentity, list[Installation]]:
        """Who authorized, and which of the App's installations GitHub says they can access."""
        exchanged = self._send(
            "POST",
            f"{WEB}/login/oauth/access_token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        ).json()
        token = exchanged.get("access_token")
        if not token:
            raise GitHubAppError(
                exchanged.get("error_description") or "GitHub did not authorize the request."
            )
        try:
            user = self._send("GET", f"{API}/user", token=token).json()
            installations = [
                Installation(i["id"], i["account"]["login"], i["account"]["type"])
                for i in self._pages(f"{API}/user/installations", "installations", token)
            ]
        finally:
            self._revoke(client_id, client_secret, token)
        return GitHubIdentity(int(user["id"]), user["login"]), installations

    def _revoke(self, client_id: str, client_secret: str, token: str) -> None:
        # Best effort: the token also expires on its own (8 hours).
        with contextlib.suppress(httpx.HTTPError):
            self._http.request(
                "DELETE",
                f"{API}/applications/{client_id}/token",
                auth=(client_id, client_secret),
                json={"access_token": token},
                headers={"Accept": "application/vnd.github+json"},
            )


def _is_json(response: httpx.Response) -> bool:
    return str(response.headers.get("content-type", "")).startswith("application/json")
