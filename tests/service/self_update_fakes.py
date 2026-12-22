"""A fake pip and a fake GitHub for the self-update: pip "installs" a
version by remembering it, the start check fails for the versions in
broken."""

from collections.abc import Sequence
from dataclasses import dataclass, field

import httpx

from app_host.commands import CommandResult
from app_host.paths import Paths
from app_host.self_update import SelfUpdater, wheel_names

WHEEL_BYTES = b"PK fake wheel"


@dataclass
class FakePip:
    installed: str | None = "1.0.0"
    broken: set[str] = field(default_factory=set)  # versions whose start check fails
    pip_fails: set[str] = field(default_factory=set)
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def __call__(self, args: Sequence[str], timeout: float | None) -> CommandResult:
        args = tuple(args)
        self.calls.append(args)
        if "--check-start" in args:
            if self.installed in self.broken:
                return CommandResult(args, 1, b"", b"check-start: brau-app: unknown key 'x'\n")
            return CommandResult(args, 0, b"", b"")
        wheels = [a for a in args if a.endswith(".whl")]
        version = wheels[0].rsplit("/", 1)[-1].split("-")[1]
        if version in self.pip_fails:
            return CommandResult(args, 1, b"", b"ERROR: No matching distribution found for fastapi>=99\n")
        self.installed = version
        return CommandResult(args, 0, b"Successfully installed\n", b"")


def github(versions: list[str], *, missing_client: set[str] = frozenset(), status: int = 200) -> httpx.Client:
    """Releases v<version> with both wheels (only app_host for missing_client)."""
    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status)
        if request.url.path == "/repos/Robert2611/app-host/releases":
            return httpx.Response(200, json=[
                {"tag_name": f"v{v}", "draft": False, "prerelease": False, "assets": [
                    {"name": name, "browser_download_url": f"https://github.com/download/{name}"}
                    for name in wheel_names(v) if not (v in missing_client and "client" in name)
                ]} for v in versions])
        if request.url.path.startswith("/download/"):
            return httpx.Response(200, content=WHEEL_BYTES)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def keep(paths: Paths, version: str) -> None:
    folder = paths.wheels_dir / version
    folder.mkdir(parents=True, exist_ok=True)
    for name in wheel_names(version):
        (folder / name).write_bytes(WHEEL_BYTES)


def updater(paths: Paths, pip: FakePip, client: httpx.Client, editable: bool = False) -> SelfUpdater:
    return SelfUpdater(paths, client, runner=pip, installed=lambda: pip.installed,
                       editable=lambda: editable, python="/opt/app-host/venv/bin/python")
