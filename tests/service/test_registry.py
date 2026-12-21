import httpx
import pytest

from app_host.registry import Ghcr, GitHubReleases, RegistryError, release_versions


def test_release_versions_are_sorted_as_numbers():
    tags = ["latest", "v1.2.0", "v1.10.0", "v1.9.3", "1.11.0", "v2.0.0-rc1", "sha-abc", "v0.1.0"]
    assert release_versions(tags) == ["v1.10.0", "v1.9.3", "v1.2.0", "v0.1.0"]


def ghcr_transport(pages, seen=None, token_status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.path == "/token":
            return httpx.Response(token_status, json={"token": "t0k"})
        assert request.headers["Authorization"] == "Bearer t0k"
        last = request.url.params.get("last")
        page = pages[last]
        headers = {}
        if page.get("next"):
            headers["Link"] = f'</v2/robert2611/brau-app/tags/list?last={page["next"]}&n=1000>; rel="next"'
        return httpx.Response(200, json={"tags": page["tags"]}, headers=headers)
    return httpx.MockTransport(handler)


def test_versions_follow_pages():
    pages = {None: {"tags": ["v1.0.0", "latest"], "next": "latest"}, "latest": {"tags": ["v1.1.0"]}}
    ghcr = Ghcr(httpx.Client(transport=ghcr_transport(pages)))
    assert ghcr.versions("ghcr.io/robert2611/brau-app") == ["v1.1.0", "v1.0.0"]


def test_token_request_uses_the_login_when_given():
    seen = []
    pages = {None: {"tags": []}}
    Ghcr(httpx.Client(transport=ghcr_transport(pages, seen)), "robert", "secret").versions("ghcr.io/robert2611/brau-app")
    token_request = seen[0]
    assert token_request.url.params["scope"] == "repository:robert2611/brau-app:pull"
    assert token_request.headers["Authorization"].startswith("Basic ")


def test_anonymous_token_request():
    seen = []
    Ghcr(httpx.Client(transport=ghcr_transport({None: {"tags": None}}, seen))).versions("ghcr.io/a/b")
    assert "Authorization" not in seen[0].headers


def test_refused_login():
    ghcr = Ghcr(httpx.Client(transport=ghcr_transport({}, token_status=401)))
    with pytest.raises(RegistryError, match="refused access"):
        ghcr.versions("ghcr.io/a/b")


def test_unreachable():
    def fail(request):
        raise httpx.ConnectError("down")

    with pytest.raises(RegistryError, match="not reachable"):
        Ghcr(httpx.Client(transport=httpx.MockTransport(fail))).versions("ghcr.io/a/b")


def test_github_releases():
    def handler(request):
        assert request.url.path == "/repos/Robert2611/app-host/releases"
        return httpx.Response(200, json=[
            {"tag_name": "v0.2.0", "draft": False, "prerelease": False,
             "assets": [{"name": "install.sh", "browser_download_url": "https://x/install.sh"}]},
            {"tag_name": "v0.10.0", "draft": False, "prerelease": False, "assets": []},
            {"tag_name": "v0.11.0", "draft": True, "prerelease": False, "assets": []},
            {"tag_name": "v0.12.0", "draft": False, "prerelease": True, "assets": []},
            {"tag_name": "dev", "draft": False, "prerelease": False, "assets": []},
        ])

    releases = GitHubReleases(httpx.Client(transport=httpx.MockTransport(handler)), "Robert2611/app-host").releases()
    assert [r.version for r in releases] == ["v0.10.0", "v0.2.0"]
    assert releases[1].assets == {"install.sh": "https://x/install.sh"}


def test_github_error():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(RegistryError, match="500"):
        GitHubReleases(client, "a/b").releases()
