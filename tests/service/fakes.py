"""Fakes of the outside world for unit tests: a scripted command runner and
an in-memory Docker."""

import hashlib
import io
import tarfile
from collections.abc import Sequence
from dataclasses import dataclass, field

from app_host.commands import CommandError, CommandResult
from app_host.docker import ComposeProject


class FakeRunner:
    """Records every command and answers from a list of (prefix, result)."""

    def __init__(self):
        self.calls: list[tuple[str, ...]] = []
        self._answers: list[tuple[tuple[str, ...], int, bytes, bytes]] = []

    def answer(self, prefix: Sequence[str], stdout: bytes = b"", returncode: int = 0, stderr: bytes = b"") -> None:
        self._answers.append((tuple(prefix), returncode, stdout, stderr))

    def __call__(self, args, timeout=None) -> CommandResult:
        args = tuple(args)
        assert all(isinstance(a, str) for a in args), args
        self.calls.append(args)
        for prefix, returncode, stdout, stderr in self._answers:
            if args[: len(prefix)] == prefix:
                return CommandResult(args, returncode, stdout, stderr)
        return CommandResult(args, 0, b"", b"")


def tar_of(name: str, data: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


@dataclass
class FakeDocker:
    """In-memory Docker: images are dicts of files, projects are running or not."""

    images: dict[str, dict[str, bytes]] = field(default_factory=dict)  # image ref -> path -> content
    pulled: list[str] = field(default_factory=list)
    running: dict[str, str] = field(default_factory=dict)  # project name -> image ref
    exec_results: dict[tuple[str, ...], CommandResult] = field(default_factory=dict)
    fail_pull: bool = False
    fail_up: bool = False

    def pull(self, image_ref: str) -> CommandResult:
        result = CommandResult(("docker", "pull", image_ref), 1 if self.fail_pull or image_ref not in self.images else 0, b"", b"")
        if not result.ok:
            raise CommandError(result)
        self.pulled.append(image_ref)
        return result

    def image_digest(self, image_ref: str) -> str:
        return f"{image_ref.rsplit(':', 1)[0]}@sha256:{hashlib.sha256(image_ref.encode()).hexdigest()}"

    def read_files(self, image_ref: str, paths: list[str]) -> dict[str, bytes]:
        files = self.images[image_ref]
        return {path: files[path] for path in paths}

    def compose_up(self, project: ComposeProject) -> CommandResult:
        if self.fail_up:
            raise CommandError(CommandResult(("docker", "compose", "up"), 1, b"", b"port is already allocated"))
        env = {k: v.strip("'") for k, v in (line.split("=", 1) for line in project.env_file.read_text().splitlines() if "=" in line)}
        self.running[project.name] = env.get("APP_IMAGE", "")
        return CommandResult(("docker", "compose", "up"), 0, b"", b"")

    def compose_down(self, project: ComposeProject) -> CommandResult:
        self.running.pop(project.name, None)
        return CommandResult(("docker", "compose", "down"), 0, b"", b"")

    def is_running(self, project: ComposeProject) -> bool:
        return project.name in self.running

    def exec(self, project: ComposeProject, command: list[str], timeout: float = 0) -> CommandResult:
        return self.exec_results.get(tuple(command), CommandResult(tuple(command), 0, b"", b""))
