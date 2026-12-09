import re
from dataclasses import dataclass
from urllib.parse import urlsplit

_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class InvalidRepositoryUrl(ValueError):
    pass


@dataclass(frozen=True)
class GitHubRepoRef:
    owner: str
    name: str

    @property
    def full_name(self) -> str:
        """Canonical identity. GitHub owner/repo names are case-insensitive."""
        return f"{self.owner}/{self.name}".lower()

    @property
    def clone_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}.git"

    @property
    def html_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"


def parse_github_url(raw: str) -> GitHubRepoRef:
    """Accept the usual ways people paste a GitHub repo URL and reduce them to owner/name.

    Accepted: https://github.com/o/r, .../o/r/, .../o/r.git, .../o/r/tree/main/src.
    Rejected: other hosts, credentials in the URL, ports, non-HTTPS schemes.
    """
    parts = urlsplit(raw.strip())
    if parts.scheme != "https":
        raise InvalidRepositoryUrl("Only https://github.com/<owner>/<repo> URLs are supported.")
    if parts.hostname not in ("github.com", "www.github.com") or parts.username or parts.port:
        raise InvalidRepositoryUrl("Only https://github.com/<owner>/<repo> URLs are supported.")
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) < 2:
        raise InvalidRepositoryUrl("The URL must include both the owner and the repository name.")
    owner, name = segments[0], segments[1]
    if name.endswith(".git"):
        name = name[: -len(".git")]
    if not (_SEGMENT.match(owner) and _SEGMENT.match(name)) or name in (".", ".."):
        raise InvalidRepositoryUrl("The owner or repository name contains invalid characters.")
    return GitHubRepoRef(owner=owner, name=name)
