"""Running external commands. Always as an argument list, never through a shell."""

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def output(self) -> str:
        """stdout and stderr as text, for logs and the UI."""
        return (self.stdout + self.stderr).decode("utf-8", errors="replace")


class CommandError(Exception):
    def __init__(self, result: CommandResult):
        self.result = result
        super().__init__(f"{' '.join(result.args)} failed with exit code {result.returncode}: {result.stderr.decode('utf-8', errors='replace').strip()}")


Runner = Callable[[Sequence[str], float | None], CommandResult]


def run(args: Sequence[str], timeout: float | None = None) -> CommandResult:
    if isinstance(args, str):
        raise TypeError("commands are argument lists, never shell strings")
    completed = subprocess.run(list(args), capture_output=True, timeout=timeout, check=False)
    return CommandResult(tuple(args), completed.returncode, completed.stdout, completed.stderr)
