"""Controlling Docker through its command line: what app-host does can always
be repeated by hand when looking for a fault.

Every app is a compose project named after the app. Its compose.yml defines
one service called "app".
"""

import io
import json
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Protocol

from .commands import CommandError, CommandResult, Runner, run

SERVICE = "app"
PULL_TIMEOUT = 15 * 60
COMMAND_TIMEOUT = 5 * 60


@dataclass(frozen=True)
class ComposeProject:
    """Where the files of one app lie on the VM."""

    name: str
    compose_file: Path
    env_file: Path

    def args(self) -> list[str]:
        return ["docker", "compose", "--project-name", self.name,
                "--file", str(self.compose_file), "--env-file", str(self.env_file)]


class Docker(Protocol):
    def pull(self, image_ref: str) -> CommandResult: ...
    def image_digest(self, image_ref: str) -> str: ...
    def read_files(self, image_ref: str, paths: list[str]) -> dict[str, bytes]: ...
    def compose_up(self, project: ComposeProject) -> CommandResult: ...
    def compose_down(self, project: ComposeProject) -> CommandResult: ...
    def is_running(self, project: ComposeProject) -> bool: ...
    def exec(self, project: ComposeProject, command: list[str], timeout: float = COMMAND_TIMEOUT) -> CommandResult: ...


class DockerCli:
    def __init__(self, runner: Runner = run):
        self._run = runner

    def _checked(self, args: list[str], timeout: float | None = COMMAND_TIMEOUT) -> CommandResult:
        result = self._run(args, timeout)
        if not result.ok:
            raise CommandError(result)
        return result

    def pull(self, image_ref: str) -> CommandResult:
        return self._checked(["docker", "pull", image_ref], PULL_TIMEOUT)

    def image_digest(self, image_ref: str) -> str:
        """Digest of the pulled image (repo@sha256:...), or the local image ID
        for an image that was built locally and never pulled."""
        result = self._checked(["docker", "image", "inspect", "--format", "{{json .RepoDigests}} {{.Id}}", image_ref])
        digests_json, _, image_id = result.stdout.decode().strip().rpartition(" ")
        digests = json.loads(digests_json) if digests_json else []
        return digests[0] if digests else image_id

    def read_files(self, image_ref: str, paths: list[str]) -> dict[str, bytes]:
        """Read files out of an image without starting it."""
        container = self._checked(["docker", "create", image_ref]).stdout.decode().strip()
        try:
            return {path: self._copy_out(container, path) for path in paths}
        finally:
            self._run(["docker", "rm", "--force", container], COMMAND_TIMEOUT)

    def _copy_out(self, container: str, path: str) -> bytes:
        # docker cp writes a tar stream to stdout when the target is -
        tar_bytes = self._checked(["docker", "cp", f"{container}:{path}", "-"]).stdout
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as archive:
            member = archive.getmember(PurePosixPath(path).name)
            if not member.isfile():
                raise ValueError(f"{path} in the image is not a regular file")
            file = archive.extractfile(member)
            assert file is not None
            return file.read()

    def compose_up(self, project: ComposeProject) -> CommandResult:
        return self._checked([*project.args(), "up", "--detach", "--remove-orphans"], PULL_TIMEOUT)

    def compose_down(self, project: ComposeProject) -> CommandResult:
        return self._checked([*project.args(), "down"])

    def is_running(self, project: ComposeProject) -> bool:
        result = self._checked([*project.args(), "ps", "--format", "json", SERVICE])
        for line in result.stdout.decode().splitlines():
            if line.strip() and json.loads(line).get("State") == "running":
                return True
        return False

    def exec(self, project: ComposeProject, command: list[str], timeout: float = COMMAND_TIMEOUT) -> CommandResult:
        """Run a command in the running app container. Returns the result
        even when the command fails, so the caller can show its output."""
        return self._run([*project.args(), "exec", "-T", SERVICE, *command], timeout)
