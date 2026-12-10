"""GitHub OAuth (web application flow) for signing in.

No scopes are requested: the access token can read only the public profile, it is used once to
learn who signed in, and it is never stored. Access to private repositories will come from the
GitHub App, with its own short-lived installation tokens, not from this token.
"""

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"


class GitHubAuthError(Exception):
    """Sign-in with GitHub failed; the message is safe to show."""


@dataclass(frozen=True)
class GitHubUser:
    id: int
    login: str
    name: str | None
    avatar_url: str | None


class GitHubOAuth(Protocol):
    def authorize_url(self, *, state: str, redirect_uri: str) -> str: ...

    def user_for_code(self, *, code: str, redirect_uri: str) -> GitHubUser: ...


class HttpGitHubOAuth:
    def __init__(self, client_id: str, client_secret: str, *, timeout: float = 15.0) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout = timeout

    def authorize_url(self, *, state: str, redirect_uri: str) -> str:
        query = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "scope": "",  # public profile only
            "allow_signup": "true",
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def user_for_code(self, *, code: str, redirect_uri: str) -> GitHubUser:
        try:
            with httpx.Client(timeout=self.timeout) as client:
                token_response = client.post(
                    TOKEN_URL,
                    data={
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                        "code": code,
                        "redirect_uri": redirect_uri,
                    },
                    headers={"Accept": "application/json"},
                )
                token_response.raise_for_status()
                payload = token_response.json()
                token = payload.get("access_token")
                if not token:
                    # e.g. bad_verification_code: the code expired or was already used.
                    raise GitHubAuthError("GitHub did not accept the sign-in. Please try again.")
                user_response = client.get(
                    USER_URL,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                )
                user_response.raise_for_status()
                data = user_response.json()
        except httpx.HTTPError as exc:
            raise GitHubAuthError("Could not reach GitHub to finish signing in.") from exc
        return GitHubUser(
            id=int(data["id"]),
            login=str(data["login"]),
            name=data.get("name"),
            avatar_url=data.get("avatar_url"),
        )
