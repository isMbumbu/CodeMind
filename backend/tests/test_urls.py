import pytest

from app.ingestion.urls import InvalidRepositoryUrl, parse_github_url


@pytest.mark.parametrize(
    "raw",
    [
        "https://github.com/psf/requests",
        "https://github.com/psf/requests/",
        "https://github.com/psf/requests.git",
        "https://github.com/PSF/Requests",
        "https://www.github.com/psf/requests/tree/main/src",
        "  https://github.com/psf/requests  ",
    ],
)
def test_equivalent_urls_share_one_identity(raw: str) -> None:
    ref = parse_github_url(raw)
    assert ref.full_name == "psf/requests"


def test_clone_url_is_https_github() -> None:
    assert (
        parse_github_url("https://github.com/psf/requests").clone_url == "https://github.com/psf/requests.git"
    )


@pytest.mark.parametrize(
    "raw",
    [
        "http://github.com/psf/requests",  # not HTTPS
        "https://gitlab.com/psf/requests",  # other host
        "https://github.com.evil.com/psf/requests",
        "https://user:token@github.com/psf/requests",  # credentials
        "https://github.com:8443/psf/requests",  # port
        "https://github.com/psf",  # no repo name
        "file:///etc/passwd",
        "https://github.com/psf/re$quests",
        "https://github.com/psf/..",
        "--upload-pack=touch /tmp/pwned",
    ],
)
def test_rejects_non_github_or_unsafe_urls(raw: str) -> None:
    with pytest.raises(InvalidRepositoryUrl):
        parse_github_url(raw)
