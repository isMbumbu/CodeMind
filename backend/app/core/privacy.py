"""Private code stays on this machine.

Code from private repositories is only ever sent to model servers that run locally (or on this
deployment's own network). A server counts as local by its host name; the configured address is
the one the model clients use, with the same fallbacks, so a blank setting means OpenAI's hosted
API and counts as hosted.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

DEFAULT_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "host.docker.internal", "ollama")

PRIVATE_CHAT_REFUSED = (
    "This is a private repository, and questions are answered by a hosted model "
    "(CHAT_BASE_URL). CodeMind never sends private code to a hosted model. Change Risk, Change "
    "Impact and Architecture work without one; to ask questions, point CHAT_BASE_URL at a local "
    "model (for example Ollama)."
)


def is_local_url(url: str | None, local_hosts: Iterable[str]) -> bool:
    if not url:
        return False  # the clients' default is OpenAI's hosted API
    host = (urlsplit(url).hostname or "").lower()
    return host in {h.lower() for h in local_hosts}
