from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from app_host_client import BackupRule

from app_host.backup_rules import NOTHING, Decision, Reason, daily_due, decide, observe, stamps
from app_host.state import AppState, FileStamp

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")
ON_CHANGE = BackupRule("on_change", timedelta(hours=1), timedelta(hours=4))
DAILY = BackupRule("daily", time="03:00")
MANUAL = BackupRule("manual")
A = {"db.sqlite3": FileStamp(mtime_ns=1, size=4096)}
B = {"db.sqlite3": FileStamp(mtime_ns=2, size=4096)}


def minutes(n):
    return timedelta(minutes=n)


# --- noticing changes

def test_stamps_of_database_and_wal(tmp_path):
    db = tmp_path / "db.sqlite3"
    assert stamps(db) == {}
    db.write_bytes(b"x" * 10)
    (tmp_path / "db.sqlite3-wal").write_bytes(b"")
    assert set(stamps(db)) == {"db.sqlite3"}  # an empty WAL holds nothing
    (tmp_path / "db.sqlite3-wal").write_bytes(b"y" * 5)
    result = stamps(db)
    assert result["db.sqlite3"].size == 10
    assert result["db.sqlite3-wal"].size == 5


def test_first_look_counts_as_a_change():
    state = observe(AppState(), A, T0)
    assert state.first_unsaved_change_at == T0
    assert state.last_change_at == T0


def test_first_look_without_a_database_is_no_change():
    state = observe(AppState(), {}, T0)
    assert state.first_unsaved_change_at is None
    assert state.db_files == {}


def test_no_change():
    state = observe(AppState(db_files=A), A, T0)
    assert state.first_unsaved_change_at is None


def test_changes_keep_the_first_and_move_the_last():
    state = observe(AppState(db_files=A), B, T0)
    state = observe(state, A, T0 + minutes(10))
    assert state.first_unsaved_change_at == T0
    assert state.last_change_at == T0 + minutes(10)


# --- on_change

def unsaved(first, last=None, **fields):
    return AppState(db_files=A, first_unsaved_change_at=first, last_change_at=last or first, **fields)


def test_on_change_waits_for_an_hour_of_quiet():
    state = unsaved(T0)
    assert decide(ON_CHANGE, state, T0 + minutes(59), UTC) == NOTHING
    assert decide(ON_CHANGE, state, T0 + minutes(60), UTC) == Decision(Reason.ON_CHANGE)


def test_on_change_backs_up_after_four_hours_of_changes_at_the_latest():
    state = unsaved(T0, last=T0 + minutes(235))
    assert decide(ON_CHANGE, state, T0 + minutes(239), UTC) == NOTHING
    assert decide(ON_CHANGE, state, T0 + minutes(240), UTC) == Decision(Reason.ON_CHANGE)


def test_on_change_without_changes():
    assert decide(ON_CHANGE, AppState(db_files=A), T0 + timedelta(days=3), UTC) == NOTHING


def test_manual_never_plans_a_backup():
    assert decide(MANUAL, unsaved(T0 - timedelta(days=30)), T0, UTC) == NOTHING


# --- retry after a failure

@pytest.mark.parametrize("rule", [ON_CHANGE, DAILY])
def test_retry_after_15_minutes(rule):
    state = unsaved(T0 - timedelta(hours=5), last_error="NAS nicht eingebunden", last_error_at=T0)
    assert decide(rule, state, T0 + minutes(14), UTC) == NOTHING
    assert decide(rule, state, T0 + minutes(15), UTC) == Decision(Reason.RETRY)


def test_an_old_error_without_changes_does_not_retry():
    state = AppState(db_files=A, last_error="Export fehlgeschlagen", last_error_at=T0)
    assert decide(ON_CHANGE, state, T0 + timedelta(hours=2), UTC) == NOTHING


# --- daily, in the local time of the VM

def test_daily_due_in_local_time():
    # 03:00 in Berlin in winter is 02:00 UTC
    assert daily_due(T0, "03:00", BERLIN) == datetime(2026, 12, 21, 3, 0, tzinfo=BERLIN)
    assert daily_due(T0, "03:00", BERLIN).astimezone(UTC).hour == 2


def test_daily_before_the_time():
    now = datetime(2026, 12, 21, 1, 59, tzinfo=UTC)
    assert decide(DAILY, unsaved(now - timedelta(hours=5)), now, BERLIN) == NOTHING


def test_daily_at_the_time_with_changes():
    now = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)
    assert decide(DAILY, unsaved(now - timedelta(hours=5)), now, BERLIN) == Decision(Reason.DAILY, mark_daily_run=True)


def test_daily_at_the_time_without_changes_only_marks_the_run():
    now = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)
    assert decide(DAILY, AppState(db_files=A), now, BERLIN) == Decision(None, mark_daily_run=True)


def test_daily_runs_once_a_day():
    run = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)
    state = unsaved(run + timedelta(hours=1), last_scheduled_run_at=run)
    # a change after the run waits for the next day
    assert decide(DAILY, state, run + timedelta(hours=10), BERLIN) == NOTHING
    assert decide(DAILY, state, run + timedelta(days=1), BERLIN) == Decision(Reason.DAILY, mark_daily_run=True)


def test_daily_is_made_up_later_the_same_day():
    # the VM was off at 03:00 and starts at 11:00
    yesterday = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)
    now = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
    state = unsaved(yesterday + timedelta(hours=8), last_scheduled_run_at=yesterday)
    assert decide(DAILY, state, now, BERLIN) == Decision(Reason.DAILY, mark_daily_run=True)
