"""When a backup is due: noticing changes in the database files and applying
the backup rule of an app. Pure functions of the time and the state, so they
can be tested with any clock."""

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from enum import StrEnum
from pathlib import Path

from app_host_client import BackupRule

from .state import AppState, FileStamp, with_changes

RETRY_AFTER = timedelta(minutes=15)


class Reason(StrEnum):
    """Why a backup runs. Stored in backups.log."""

    ON_CHANGE = "on_change"
    DAILY = "daily"
    RETRY = "retry"
    MANUAL = "manual"  # button in the UI
    UPDATE = "update"  # before an update


def stamps(database: Path) -> dict[str, FileStamp]:
    """Modification time and size of the database and its WAL file. Reading
    a SQLite database changes neither; every write changes at least one.
    An empty WAL file holds nothing and counts as missing: opening the
    database, also for a backup, may create one."""
    result = {}
    wal = database.with_name(database.name + "-wal")
    for path in (database, wal):
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        if path == wal and info.st_size == 0:
            continue
        result[path.name] = FileStamp(mtime_ns=info.st_mtime_ns, size=info.st_size)
    return result


def observe(state: AppState, current: dict[str, FileStamp], now: datetime) -> AppState:
    """Record whether the database changed since it was last looked at.

    Without an earlier look (fresh start, lost state.json) it counts as a
    change: app-host can't know what happened, so it backs up soon.
    A database that doesn't exist yet is no change.
    """
    changed = current != state.db_files if state.db_files is not None else bool(current)
    update: dict = {"db_files": current}
    if changed:
        update["last_change_at"] = now
        if state.first_unsaved_change_at is None:
            update["first_unsaved_change_at"] = now
    return with_changes(state, **update)


@dataclass(frozen=True)
class Decision:
    reason: Reason | None  # a backup to run now, or None
    mark_daily_run: bool = False  # the daily run of today is over, with or without a backup


NOTHING = Decision(None)


def decide(rule: BackupRule, state: AppState, now: datetime, local_tz: tzinfo) -> Decision:
    """What the backup rule asks for at now (UTC). local_tz is the time zone
    of the VM, in which the time of the daily rule is meant."""
    if rule.schedule == "manual":
        return NOTHING
    unsaved = state.first_unsaved_change_at is not None
    if state.last_error is not None and state.last_error_at is not None:
        # after a failure the retry interval decides, whatever the rule says
        if unsaved and now - state.last_error_at >= RETRY_AFTER:
            return Decision(Reason.RETRY)
        if unsaved:
            return NOTHING
    if rule.schedule == "on_change":
        if not unsaved:
            return NOTHING
        assert rule.quiet is not None and rule.max_delay is not None
        quiet_over = state.last_change_at is not None and now - state.last_change_at >= rule.quiet
        too_long = now - state.first_unsaved_change_at >= rule.max_delay
        return Decision(Reason.ON_CHANGE) if quiet_over or too_long else NOTHING
    # daily
    assert rule.time is not None
    due = daily_due(now, rule.time, local_tz)
    if now < due or (state.last_scheduled_run_at is not None and state.last_scheduled_run_at >= due):
        return NOTHING
    # also made up later the same day, e.g. after the VM was off at the time
    return Decision(Reason.DAILY if unsaved else None, mark_daily_run=True)


def daily_due(now: datetime, time: str, local_tz: tzinfo) -> datetime:
    """Today's time of the daily rule, in the local time of the VM."""
    hour, minute = (int(part) for part in time.split(":"))
    local_now = now.astimezone(local_tz)
    return local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
