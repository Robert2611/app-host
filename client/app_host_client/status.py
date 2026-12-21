"""The status file that app-host writes for every app every minute.

app-host writes it, apps only read it. When it is missing or older than
max_age, app-host is not running and the app shows a warning.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from importlib import resources
from pathlib import Path

from ._schema import schema_issues

FORMAT_VERSION = 1
FILE_NAME = "status.json"
DEFAULT_MAX_AGE = timedelta(minutes=10)


def versioned_file_name(format_version: int) -> str:
    """Name under which app-host keeps writing an older format: status.v1.json"""
    return f"status.v{format_version}.json"


@dataclass(frozen=True)
class StatusFile:
    """Contents of status.json, format version 1."""

    written_at: datetime
    app_host_url: str
    backup_last_success_at: datetime | None
    backup_error: str | None
    nas_mounted: bool
    installed_version: str
    latest_version: str | None

    def to_dict(self) -> dict:
        return {
            "format_version": FORMAT_VERSION,
            "written_at": _format_time(self.written_at),
            "app_host_url": self.app_host_url,
            "backup": {
                "last_success_at": _format_time(self.backup_last_success_at),
                "error": self.backup_error,
                "nas_mounted": self.nas_mounted,
            },
            "update": {
                "installed_version": self.installed_version,
                "latest_version": self.latest_version,
            },
        }

    @classmethod
    def from_dict(cls, data) -> "StatusFile":
        """Raises ValueError when data doesn't match the schema."""
        issues = schema_issues("status", data)
        if issues:
            raise ValueError("; ".join(str(i) for i in issues))
        backup, update = data["backup"], data["update"]
        return cls(
            written_at=_parse_time(data["written_at"]),
            app_host_url=data["app_host_url"],
            backup_last_success_at=_parse_time(backup["last_success_at"]),
            backup_error=backup["error"],
            nas_mounted=backup["nas_mounted"],
            installed_version=update["installed_version"],
            latest_version=update["latest_version"],
        )


class Problem(StrEnum):
    APP_HOST_UNREACHABLE = "app_host_unreachable"
    BACKUP_FAILED = "backup_failed"
    NAS_NOT_MOUNTED = "nas_not_mounted"


@dataclass(frozen=True)
class StatusView:
    """What an app shows about app-host. to_dict() is what the warning
    component in the browser expects."""

    problems: tuple[Problem, ...]
    backup_error: str | None = None
    last_backup_at: datetime | None = None
    installed_version: str | None = None
    latest_version: str | None = None
    update_available: bool = False
    app_host_url: str | None = None

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "problems": [str(p) for p in self.problems],
            "backup_error": self.backup_error,
            "last_backup_at": _format_time(self.last_backup_at),
            "installed_version": self.installed_version,
            "latest_version": self.latest_version,
            "update_available": self.update_available,
            "app_host_url": self.app_host_url,
        }


UNREACHABLE = StatusView(problems=(Problem.APP_HOST_UNREACHABLE,))


def read_status(status_dir: Path, now: datetime | None = None, max_age: timedelta = DEFAULT_MAX_AGE) -> StatusView:
    """Read the status file in status_dir and turn it into what the app shows.

    Never raises: a missing, unreadable or invalid file means app-host is
    not reachable.
    """
    status = _load(status_dir)
    if status is None:
        return UNREACHABLE
    now = now or datetime.now(UTC)
    update_available = status.latest_version is not None and _version_key(status.latest_version) > _version_key(status.installed_version)
    common = dict(
        backup_error=status.backup_error,
        last_backup_at=status.backup_last_success_at,
        installed_version=status.installed_version,
        latest_version=status.latest_version,
        update_available=update_available,
        app_host_url=status.app_host_url,
    )
    if now - status.written_at > max_age:
        # the rest is stale, but the link and the last backup still help
        return StatusView(problems=(Problem.APP_HOST_UNREACHABLE,), **common)
    problems = []
    if not status.nas_mounted:
        problems.append(Problem.NAS_NOT_MOUNTED)
    if status.backup_error is not None:
        problems.append(Problem.BACKUP_FAILED)
    return StatusView(problems=tuple(problems), **common)


def warning_js() -> bytes:
    """The warning component for the browser, for the app to serve, e.g. as
    /app-host-warning.js. It shows what StatusView.to_dict() returns."""
    return resources.files(__package__).joinpath("static/warning.js").read_bytes()


def _load(status_dir: Path) -> StatusFile | None:
    # status.json holds the newest format. When app-host is newer than this
    # package, it keeps writing our format as status.v<n>.json.
    data = _read_json(status_dir / FILE_NAME)
    if isinstance(data, dict) and data.get("format_version") != FORMAT_VERSION:
        data = _read_json(status_dir / versioned_file_name(FORMAT_VERSION))
    if data is None:
        return None
    try:
        return StatusFile.from_dict(data)
    except ValueError:
        return None


def _read_json(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _parse_time(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


def _format_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.removeprefix("v").split("."))
