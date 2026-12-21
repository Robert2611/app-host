"""The description file app.yaml that every app ships in its image."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Literal

import yaml

from ._schema import Issue, format_path, issue_from_error, validator

SUPPORTED_FORMAT_VERSIONS = (1,)

# settings must not collide with the variables app-host sets for compose.yml
RESERVED_SETTING_PREFIX = "APP_"

DEFAULT_HEALTH_TIMEOUT = timedelta(seconds=60)
DEFAULT_QUIET = timedelta(hours=1)
DEFAULT_MAX_DELAY = timedelta(hours=4)

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class DescriptionError(ValueError):
    """The description file is invalid. issues lists every problem found."""

    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("\n".join(str(issue) for issue in issues))


@dataclass(frozen=True)
class Setting:
    name: str
    label: str
    secret: bool = False


@dataclass(frozen=True)
class BackupRule:
    schedule: Literal["on_change", "daily", "manual"]
    quiet: timedelta | None = None  # on_change
    max_delay: timedelta | None = None  # on_change
    time: str | None = None  # daily, "HH:MM" local time of the VM


DEFAULT_BACKUP_RULE = BackupRule("on_change", DEFAULT_QUIET, DEFAULT_MAX_DELAY)


@dataclass(frozen=True)
class AppDescription:
    format_version: int
    name: str
    title: str
    image: str
    default_port: int
    user: str
    database: PurePosixPath
    health_check_path: str
    health_check_timeout: timedelta
    export_command: tuple[str, ...] | None
    settings: tuple[Setting, ...]
    backup: BackupRule


def parse_duration(text: str) -> timedelta:
    """"90s", "30m", "1h", "2d" -> timedelta. The schema checks the form."""
    return timedelta(seconds=int(text[:-1]) * _UNITS[text[-1]])


def load_description(path: Path) -> AppDescription:
    """Read and check an app.yaml file. Raises DescriptionError."""
    try:
        text = path.read_text("utf-8")
    except OSError as e:
        raise DescriptionError([Issue("", f"cannot read {path}: {e.strerror}")]) from e
    except UnicodeDecodeError as e:
        raise DescriptionError([Issue("", f"{path} is not UTF-8 text")]) from e
    return parse_description_text(text)


def parse_description_text(text: str) -> AppDescription:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" in line {mark.line + 1}" if mark else ""
        problem = getattr(e, "problem", None) or str(e)
        raise DescriptionError([Issue("", f"invalid YAML{where}: {problem}")]) from e
    return parse_description(data)


def parse_description(data) -> AppDescription:
    """Check already parsed data. Raises DescriptionError."""
    if not isinstance(data, Mapping):
        raise DescriptionError([Issue("", "the file must contain a mapping of fields")])
    version = data.get("format_version")
    if version is None:
        raise DescriptionError([Issue("format_version", "missing required field")])
    if isinstance(version, bool) or version not in SUPPORTED_FORMAT_VERSIONS:
        supported = ", ".join(str(v) for v in SUPPORTED_FORMAT_VERSIONS)
        raise DescriptionError([Issue(
            "format_version",
            f"unknown format version {version!r}; this version of app-host supports {supported}",
        )])

    issues = _schema_issues(data)
    if not issues:
        issues = _semantic_issues(data)
    if issues:
        raise DescriptionError(issues)
    return _build(data)


def parse_backup_rule(data) -> BackupRule:
    """Check a backup rule on its own, in the same form as the backup field
    of app.yaml. app-host uses it for the rule set in its UI. Raises
    DescriptionError."""
    issues = _backup_issues(data)
    if not issues:
        issues = _semantic_issues({"database": "x", "backup": data})
    if issues:
        raise DescriptionError(issues)
    return _build_backup(data)


def _schema_issues(data: Mapping) -> list[Issue]:
    issues = []
    for error in validator("app").iter_errors(data):
        if error.validator == "oneOf" and list(error.absolute_path) == ["backup"]:
            issues.extend(_backup_issues(data["backup"]))
        else:
            issues.append(issue_from_error(error))
    return sorted(issues, key=lambda i: i.path)


def _backup_issues(backup) -> list[Issue]:
    """The backup rule is one of several shapes; report the errors of the
    shape its schedule names instead of the errors of every shape."""
    if not isinstance(backup, Mapping):
        return [Issue("backup", "must be a mapping with a schedule")]
    branches = validator("app").schema["properties"]["backup"]["oneOf"]
    for branch in branches:
        if branch["properties"]["schedule"]["const"] == backup.get("schedule"):
            branch_validator = validator("app").evolve(schema=branch)
            return [issue_from_error(e, ("backup",)) for e in branch_validator.iter_errors(backup)]
    names = ", ".join(b["properties"]["schedule"]["const"] for b in branches)
    return [Issue("backup.schedule", f"must be one of {names}, got {backup.get('schedule')!r}")]


def _semantic_issues(data: Mapping) -> list[Issue]:
    issues = []
    if any(part in (".", "..") for part in data["database"].split("/")):
        issues.append(Issue("database", "must stay inside the data folder, without . or .. segments"))
    seen = set()
    for index, setting in enumerate(data.get("settings", [])):
        name = setting["name"]
        path = format_path(("settings", index, "name"))
        if name.startswith(RESERVED_SETTING_PREFIX):
            issues.append(Issue(path, f"{name!r} is reserved: names starting with {RESERVED_SETTING_PREFIX} are set by app-host"))
        if name in seen:
            issues.append(Issue(path, f"{name!r} appears more than once"))
        seen.add(name)
    backup = data.get("backup")
    if backup and backup["schedule"] == "on_change":
        quiet = parse_duration(backup["quiet"]) if "quiet" in backup else DEFAULT_QUIET
        max_delay = parse_duration(backup["max_delay"]) if "max_delay" in backup else DEFAULT_MAX_DELAY
        if quiet > max_delay:
            issues.append(Issue("backup", "quiet must not be longer than max_delay"))
    return issues


def _build(data: Mapping) -> AppDescription:
    health = data["health_check"]
    export = data.get("export_command")
    return AppDescription(
        format_version=data["format_version"],
        name=data["name"],
        title=data["title"],
        image=data["image"],
        default_port=data["default_port"],
        user=data["user"],
        database=PurePosixPath(data["database"]),
        health_check_path=health["path"],
        health_check_timeout=parse_duration(health["timeout"]) if "timeout" in health else DEFAULT_HEALTH_TIMEOUT,
        export_command=tuple(export) if export else None,
        settings=tuple(Setting(s["name"], s["label"], s.get("secret", False)) for s in data.get("settings", [])),
        backup=_build_backup(data.get("backup")),
    )


def _build_backup(backup: Mapping | None) -> BackupRule:
    if backup is None:
        return DEFAULT_BACKUP_RULE
    schedule = backup["schedule"]
    if schedule == "on_change":
        return BackupRule(
            "on_change",
            quiet=parse_duration(backup["quiet"]) if "quiet" in backup else DEFAULT_QUIET,
            max_delay=parse_duration(backup["max_delay"]) if "max_delay" in backup else DEFAULT_MAX_DELAY,
        )
    if schedule == "daily":
        return BackupRule("daily", time=backup["time"])
    return BackupRule("manual")
