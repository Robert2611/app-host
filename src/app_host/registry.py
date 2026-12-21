"""Versions of apps on ghcr.io and releases of app-host on GitHub."""

import re
from dataclasses import dataclass

import httpx

from .config import VERSION_PATTERN

GHCR = "https://ghcr.io"
GITHUB_API = "https://api.github.com"
TIMEOUT = 30.0


class RegistryError(Exception):
    pass


def version_key(version: str) -> tuple[int, int, int]:
    major, minor, patch = version.removeprefix("v").split(".")
    return int(major), int(minor), int(patch)


def release_versions(tags: list[str]) -> list[str]:
    """Only release tags v<x.y.z>, newest first."""
    return sorted((t for t in tags if re.fullmatch(VERSION_PATTERN, t)), key=version_key, reverse=True)


class Ghcr:
    """Reads the tags of images on ghcr.io with the Docker registry API."""

    def __init__(self, client: httpx.Client, user: str | None = None, token: str | None = None):
        self._client = client
        self._auth = (user, token) if user and token else None

    def versions(self, image: str) -> list[str]:
        """Release versions of image (ghcr.io/<owner>/<name>), newest first."""
        repository = image.removeprefix("ghcr.io/")
        bearer = self._token(repository)
        tags: list[str] = []
        url: str | None = f"{GHCR}/v2/{repository}/tags/list?n=1000"
        while url:
            response = self._get(url, headers={"Authorization": f"Bearer {bearer}"})
            tags += response.json().get("tags") or []
            url = _next_link(response)
        return release_versions(tags)

    def _token(self, repository: str) -> str:
        response = self._get(
            f"{GHCR}/token",
            params={"scope": f"repository:{repository}:pull", "service": "ghcr.io"},
            auth=self._auth,
        )
        token = response.json().get("token")
        if not token:
            raise RegistryError(f"ghcr.io gave no token for {repository}")
        return token

    def _get(self, url: str, **kwargs) -> httpx.Response:
        try:
            response = self._client.get(url, timeout=TIMEOUT, **kwargs)
        except httpx.HTTPError as e:
            raise RegistryError(f"ghcr.io not reachable: {e.__class__.__name__}") from e
        if response.status_code in (401, 403):
            raise RegistryError("ghcr.io refused access; check the ghcr login in secrets.env")
        if response.status_code == 404:
            raise RegistryError(f"image not found on ghcr.io: {url.split('/v2/')[-1].split('/tags')[0]}")
        if response.status_code != 200:
            raise RegistryError(f"ghcr.io answered {response.status_code}")
        return response


def _next_link(response: httpx.Response) -> str | None:
    # Link: </v2/<repo>/tags/list?last=x&n=1000>; rel="next"
    link = response.links.get("next", {}).get("url")
    if not link:
        return None
    return link if link.startswith("http") else f"{GHCR}{link}"


@dataclass(frozen=True)
class Release:
    version: str
    assets: dict[str, str]  # file name -> download URL


class GitHubReleases:
    """Releases of a repository on GitHub, for the self-update of app-host."""

    def __init__(self, client: httpx.Client, repository: str):
        self._client = client
        self._repository = repository

    def releases(self) -> list[Release]:
        """Published release versions, newest first. Drafts, prereleases
        and tags that aren't v<x.y.z> are left out."""
        url = f"{GITHUB_API}/repos/{self._repository}/releases"
        try:
            response = self._client.get(url, params={"per_page": 100}, timeout=TIMEOUT,
                                        headers={"Accept": "application/vnd.github+json"})
        except httpx.HTTPError as e:
            raise RegistryError(f"GitHub not reachable: {e.__class__.__name__}") from e
        if response.status_code != 200:
            raise RegistryError(f"GitHub answered {response.status_code}")
        releases = [
            Release(r["tag_name"], {a["name"]: a["browser_download_url"] for a in r.get("assets", [])})
            for r in response.json()
            if not r.get("draft") and not r.get("prerelease") and re.fullmatch(VERSION_PATTERN, r.get("tag_name", ""))
        ]
        return sorted(releases, key=lambda r: version_key(r.version), reverse=True)
