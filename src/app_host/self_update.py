"""Updating app-host itself from its GitHub releases (pattern of BarBot4).

Every release carries two wheels of the same version: app_host and
app_host_client. An update

  1. downloads both into wheels/<version>/ (install.sh keeps the installed
     version's wheels there too),
  2. installs them with the pip of the running venv,
  3. starts the new version once with `app-host --check-start`,
  4. on success keeps the wheels of the new and the previous version and
     tells the caller to restart; systemd starts the new version (no sudo),
  5. on failure installs the wheels of the previous version again.

    app-host-update            install the newest release
    app-host-update --check    only show the versions
    app-host-update --previous go back to the version installed before

Messages of SelfUpdateError are shown in the UI and therefore German.
"""

import argparse
import json
import logging
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

import httpx

from .commands import CommandResult, run
from .paths import Paths
from .registry import GitHubReleases, RegistryError, Release, version_key

log = logging.getLogger(__name__)

REPOSITORY = "Robert2611/app-host"
PACKAGES = ("app_host", "app_host_client")
INSTALL_TIMEOUT = 900.0  # pip may download new dependencies
CHECK_TIMEOUT = 120.0
DOWNLOAD_TIMEOUT = 120.0


class SelfUpdateError(Exception):
    pass


@dataclass(frozen=True)
class Kept:
    """The wheels of one version in wheels/<version>/."""

    version: str  # "1.2.0", without the v
    folder: Path

    @property
    def wheels(self) -> list[Path]:
        return sorted(self.folder.glob("*.whl"))


def installed_version() -> str | None:
    try:
        return metadata.version("app-host")
    except metadata.PackageNotFoundError:
        return None


def is_editable_install() -> bool:
    """A checkout installed with pip install -e is updated with git, not here."""
    try:
        text = metadata.distribution("app-host").read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        return False
    try:
        info = json.loads(text or "{}")
    except ValueError:
        return False
    return bool((info.get("dir_info") or {}).get("editable"))


def wheel_names(version: str) -> list[str]:
    """The asset names of a release v<version>."""
    return [f"{package}-{version}-py3-none-any.whl" for package in PACKAGES]


def is_newer(version: str, installed: str | None) -> bool:
    if installed is None or ".dev" in installed or "+" in installed:
        return True  # a development build: any release counts as newer
    try:
        return version_key(version) > version_key(installed)
    except ValueError:
        return True


Runner = Callable[[Sequence[str], float | None], CommandResult]
Progress = Callable[[str], None]
EDITABLE = "app-host ist aus einem Checkout installiert (pip install -e) und wird mit git aktualisiert."


@dataclass
class SelfUpdater:
    paths: Paths
    client: httpx.Client
    runner: Runner = run
    installed: Callable[[], str | None] = installed_version
    editable: Callable[[], bool] = is_editable_install
    python: str = sys.executable

    def kept_versions(self) -> list[Kept]:
        """Kept versions with both wheels, newest first."""
        folder = self.paths.wheels_dir
        if not folder.is_dir():
            return []
        kept = [Kept(sub.name, sub) for sub in folder.iterdir()
                if sub.is_dir() and all((sub / name).is_file() for name in wheel_names(sub.name))]
        return sorted(kept, key=lambda k: _sort_key(k.version), reverse=True)

    def previous(self) -> Kept | None:
        """The kept version to go back to: the newest one that isn't installed."""
        installed = self.installed()
        return next((k for k in self.kept_versions() if k.version != installed), None)

    def latest(self) -> Release:
        """The newest release that carries both wheels."""
        try:
            found = GitHubReleases(self.client, REPOSITORY).releases()
        except RegistryError as e:
            raise SelfUpdateError(f"Die Releases von app-host ließen sich nicht abrufen: {e}") from e
        for release in found:
            if all(name in release.assets for name in wheel_names(release.version.removeprefix("v"))):
                return release
        raise SelfUpdateError("Kein Release von app-host mit beiden Wheels gefunden.")

    def update(self, progress: Progress = lambda step: None) -> str:
        """Install the newest release. Returns its version; the caller restarts."""
        if self.editable():
            raise SelfUpdateError(EDITABLE)
        progress("Neueste Version wird gesucht")
        release = self.latest()
        version = release.version.removeprefix("v")
        if not is_newer(version, self.installed()):
            raise SelfUpdateError(f"Version {self.installed()} ist schon die neueste.")
        progress(f"Version {version} wird geladen")
        self.install(self.download(release), progress)
        return version

    def go_back(self, progress: Progress = lambda step: None) -> str:
        if self.editable():
            raise SelfUpdateError(EDITABLE)
        kept = self.previous()
        if kept is None:
            raise SelfUpdateError("Keine vorherige Version gespeichert.")
        self.install(kept, progress)
        return kept.version

    def download(self, release: Release) -> Kept:
        version = release.version.removeprefix("v")
        folder = self.paths.wheels_dir / version
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise SelfUpdateError(f"{folder} ließ sich nicht anlegen: {e.strerror or e}. Bitte install.sh ausführen.") from e
        for name in wheel_names(version):
            partial = folder / f".{name}.part"
            try:
                with self.client.stream("GET", release.assets[name], timeout=DOWNLOAD_TIMEOUT,
                                        follow_redirects=True) as response:
                    response.raise_for_status()
                    with partial.open("wb") as file:
                        for chunk in response.iter_bytes():
                            file.write(chunk)
            except (httpx.HTTPError, OSError) as e:
                partial.unlink(missing_ok=True)
                raise SelfUpdateError(f"Der Download von {name} ist fehlgeschlagen: {e.__class__.__name__}.") from e
            partial.replace(folder / name)
        return Kept(version, folder)

    def install(self, kept: Kept, progress: Progress = lambda step: None) -> None:
        """Install the wheels of kept and check that the new version starts.
        On failure the kept wheels of the version installed before go back
        in, and the failed version is removed, so it is never offered to go
        back to. On success only the new and the previous version are kept."""
        before = self.installed()
        previous = next((k for k in self.kept_versions() if k.version == before and k.folder != kept.folder), None)
        try:
            progress(f"Version {kept.version} wird installiert")
            self._pip_install(kept)
            progress("Probestart der neuen Version")
            self._run([self.python, "-m", "app_host", "--check-start"], CHECK_TIMEOUT, "startet nicht")
        except SelfUpdateError as e:
            log.error("self-update to %s failed: %s", kept.version, e)
            shutil.rmtree(kept.folder, ignore_errors=True)
            if previous is None:
                raise SelfUpdateError(f"{e} Keine vorherige Version gespeichert: bitte install.sh ausführen.") from e
            progress(f"Version {previous.version} wird wieder installiert")
            self._pip_install(previous)
            raise SelfUpdateError(f"{e} Version {previous.version} wurde wieder installiert.") from e
        keep = {kept.folder, previous.folder if previous else None}
        for other in self.kept_versions():
            if other.folder not in keep:
                shutil.rmtree(other.folder, ignore_errors=True)
        log.info("self-update: version %s installed", kept.version)

    def _pip_install(self, kept: Kept) -> None:
        wheels = [str(w) for w in kept.wheels]
        pip = [self.python, "-m", "pip", "install", "--no-input", "--disable-pip-version-check"]
        # --force-reinstall --no-deps: also when going back to a version pip
        # counts as installed, without reinstalling every dependency
        self._run([*pip, "--force-reinstall", "--no-deps", *wheels], INSTALL_TIMEOUT)
        # then new dependencies from PyPI; present ones stay as they are
        self._run([*pip, *wheels], INSTALL_TIMEOUT)

    def _run(self, args: list[str], timeout: float, what: str = "ließ sich nicht installieren") -> None:
        try:
            result = self.runner(args, timeout)
        except (OSError, subprocess.SubprocessError) as e:
            raise SelfUpdateError(f"Die Version {what}: {e.__class__.__name__}.") from e
        log.info("self-update: %s\n%s", " ".join(args), result.output)
        if not result.ok:
            lines = [line for line in result.output.splitlines() if line.strip()]
            raise SelfUpdateError(f"Die Version {what}: {lines[-1] if lines else 'unbekannter Fehler'}.")


def _sort_key(version: str) -> tuple:
    try:
        return version_key(version)
    except ValueError:
        return (-1,)


def main(argv: list[str] | None = None) -> int:
    """app-host-update; run it as the user app-host, then restart the service."""
    parser = argparse.ArgumentParser(prog="app-host-update", description="Update app-host from its GitHub releases")
    parser.add_argument("--check", action="store_true", help="only show the installed and the newest version")
    parser.add_argument("--previous", action="store_true", help="go back to the version installed before")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with httpx.Client() as client:
        updater = SelfUpdater(Paths(), client)
        print(f"Installed: {updater.installed() or 'unknown'}")
        try:
            if args.check:
                print(f"Newest release: {updater.latest().version}")
                previous = updater.previous()
                print(f"Previous version: {previous.version if previous else 'none'}")
                return 0
            version = updater.go_back(print) if args.previous else updater.update(print)
        except SelfUpdateError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
    print(f"Installed {version}. Restart the service: sudo systemctl restart app-host")
    return 0
