"""state.json: what app-host needs to carry on after a restart, mainly where
each app stands with its backup rule."""

import json
import logging
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .files import write_json_atomic
from .paths import Paths

log = logging.getLogger(__name__)


class FileStamp(BaseModel):
    """What app-host last saw of a database file, to notice changes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mtime_ns: int
    size: int


class AppState(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    first_unsaved_change_at: datetime | None = None
    last_change_at: datetime | None = None
    # file name (<db>, <db>-wal) -> last seen stamp; None: never looked yet,
    # which counts as an unsaved change (after a fresh start or a lost state)
    db_files: dict[str, FileStamp] | None = None
    last_backup_at: datetime | None = None
    last_backup_sha256: str | None = None
    last_backup_file: str | None = None
    # daily rule: when the run of a day was last made (with or without a backup)
    last_scheduled_run_at: datetime | None = None
    # a backup failed and the changes are still unsaved; retried after 15 minutes
    last_error: str | None = None
    last_error_at: datetime | None = None
    # the database was backed up, but its JSON export failed; shown, not retried
    export_error: str | None = None
    # newest release on ghcr.io and when it was last looked up
    latest_version: str | None = None
    versions_checked_at: datetime | None = None
    # looking up versions or an automatic update failed
    update_error: str | None = None


def with_changes(state: AppState, **changes) -> AppState:
    """A copy of state with changes, checked like a new AppState."""
    return AppState.model_validate({**state.model_dump(), **changes})


class State(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format_version: Literal[1] = 1
    apps: dict[str, AppState] = Field(default_factory=dict)


def load_state(paths: Paths, now: datetime | None = None) -> State:
    """A missing file is an empty state.

    A broken file is moved aside as state.json.broken-<time> and app-host
    starts with an empty state. Nothing is lost that matters: an app without
    a state counts as having unsaved changes, so it gets backed up soon.
    """
    path = paths.state_file
    try:
        return State.model_validate(json.loads(path.read_text("utf-8")))
    except FileNotFoundError:
        return State()
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as e:
        stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
        broken = path.with_name(f"{path.name}.broken-{stamp}")
        log.error("%s is broken (%s), moved it to %s and started with an empty state", path, e, broken)
        try:
            path.replace(broken)
        except OSError:
            log.exception("could not move %s aside", path)
        return State()


def save_state(paths: Paths, state: State) -> None:
    paths.state_file.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(paths.state_file, state.model_dump(mode="json"))
