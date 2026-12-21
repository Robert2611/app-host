import json
import sqlite3
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app_host.backup import (
    MARKER,
    BackupTarget,
    backup_tick,
    list_backups,
    run_backup,
    verify_backup,
)
from app_host.backup_rules import Reason, stamps
from app_host.commands import CommandResult
from app_host.config import AppConfig, Config
from app_host.docker import ComposeProject
from app_host.state import AppState, State, load_state
from app_host.store import Store

from .fakes import FakeDocker

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
EXPORT = ("python", "/app/export.py")


def make_db(path: Path, rows=1, wal=False) -> None:
    connection = sqlite3.connect(path)
    if wal:
        connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE IF NOT EXISTS t (x INTEGER)")
    connection.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    connection.commit()
    connection.close()


@pytest.fixture
def target(tmp_path) -> BackupTarget:
    app_dir = tmp_path / "apps" / "brau-app"
    (app_dir / "data").mkdir(parents=True)
    nas = tmp_path / "nas"
    nas.mkdir()
    (nas / MARKER).write_text("")
    make_db(app_dir / "data" / "brau.sqlite3")
    return BackupTarget(app="brau-app", database=app_dir / "data" / "brau.sqlite3", work_dir=app_dir,
                        nas_root=nas, version="v1.2.0", image="ghcr.io/robert2611/brau-app")


def run(target, state=None, now=T0, docker=None, reason=Reason.MANUAL):
    return run_backup(target, state or AppState(), reason, now, docker or FakeDocker())


def temp_files(*folders):
    return [p.name for folder in folders if folder.exists() for p in folder.iterdir() if p.name.endswith(".tmp")]


def test_creates_a_backup(target):
    state, outcome = run(target, AppState(first_unsaved_change_at=T0, db_files={}))
    assert outcome.result == "created"
    assert outcome.file == "20261221T120000Z_v1.2.0.sqlite3"
    backup = target.nas_dir / outcome.file
    assert stat.S_IMODE(backup.stat().st_mode) == 0o640
    assert sqlite3.connect(backup).execute("SELECT count(*) FROM t").fetchone()[0] == 1

    [entry] = list_backups(target.nas_dir)
    assert entry["file"] == outcome.file
    assert entry["version"] == "v1.2.0"
    assert entry["image"] == "ghcr.io/robert2611/brau-app"
    assert entry["digest"].startswith("ghcr.io/robert2611/brau-app@sha256:")
    assert entry["reason"] == "manual"
    assert entry["export_file"] is None

    assert state.first_unsaved_change_at is None
    assert state.last_backup_at == T0
    assert state.last_backup_file == outcome.file
    assert state.last_backup_sha256 == entry["sha256"]
    assert state.last_error is None
    assert state.db_files == stamps(target.database)
    assert temp_files(target.work_dir, target.nas_dir) == []


def test_same_content_writes_nothing_new(target):
    state, first = run(target)
    state, second = run(target, state, now=T0 + timedelta(hours=1))
    assert second.result == "unchanged"
    assert second.file == first.file
    assert len(list_backups(target.nas_dir)) == 1


def test_new_content_gives_a_new_file_and_keeps_the_old(target):
    state, first = run(target)
    make_db(target.database, rows=3)
    state, second = run(target, state, now=T0 + timedelta(hours=1))
    assert second.result == "created"
    assert {first.file, second.file} <= {p.name for p in target.nas_dir.iterdir()}
    assert [e["file"] for e in list_backups(target.nas_dir)] == [second.file, first.file]


def test_same_second_never_overwrites(target):
    state, first = run(target)
    make_db(target.database, rows=3)
    _, second = run(target, state)
    assert second.file == "20261221T120000Z_v1.2.0_2.sqlite3"
    assert sqlite3.connect(target.nas_dir / first.file).execute("SELECT count(*) FROM t").fetchone()[0] == 1


def test_missing_marker_writes_nothing(target):
    (target.nas_root / MARKER).unlink()
    before = AppState(first_unsaved_change_at=T0)
    state, outcome = run(target, before)
    assert outcome.result == "failed"
    assert "Marker-Datei" in outcome.error
    assert not target.nas_dir.exists()
    assert state.first_unsaved_change_at == T0  # still unsaved
    assert state.last_error == outcome.error
    assert state.last_error_at == T0


def test_missing_database(target):
    target.database.unlink()
    state, outcome = run(target, AppState(last_error="x", last_error_at=T0))
    assert outcome.result == "no_database"
    assert outcome.ok
    assert state.last_error is None
    assert not target.database.exists()  # not created by the backup


def test_broken_database_fails(target):
    target.database.write_bytes(b"this is not a database" * 100)
    state, outcome = run(target)
    assert outcome.result == "failed"
    assert "Sicherung fehlgeschlagen" in outcome.error
    assert not target.nas_dir.exists() or list_backups(target.nas_dir) == []
    assert temp_files(target.work_dir) == []


def with_export(target):
    project = ComposeProject("brau-app", Path("compose.yml"), Path(".env"))
    return BackupTarget(**{**target.__dict__, "export_command": EXPORT, "project": project})


def test_export_is_stored_next_to_the_backup(target):
    docker = FakeDocker(exec_results={EXPORT: CommandResult(EXPORT, 0, b'{"entries": []}', b"")})
    _, outcome = run(with_export(target), docker=docker)
    [entry] = list_backups(target.nas_dir)
    assert entry["export_file"] == "20261221T120000Z_v1.2.0.json"
    assert json.loads((target.nas_dir / entry["export_file"]).read_text()) == {"entries": []}
    assert outcome.error is None


@pytest.mark.parametrize(("result", "message"), [
    (CommandResult(EXPORT, 1, b"", b"Traceback"), "Exit-Code 1"),
    (CommandResult(EXPORT, 0, b"not json", b""), "kein gültiges JSON"),
])
def test_failed_export_keeps_the_database_backup(target, result, message):
    docker = FakeDocker(exec_results={EXPORT: result})
    state, outcome = run(with_export(target), docker=docker)
    assert outcome.result == "created"
    assert message in outcome.error
    assert state.export_error == outcome.error
    assert state.last_error is None  # a failed export is no failed backup: no retry
    assert state.first_unsaved_change_at is None
    [entry] = list_backups(target.nas_dir)
    assert entry["export_file"] is None


def test_live_wal_database_is_not_changed(target):
    """The copy reads the live database while the app holds it open, and
    leaves its files as they were (no checkpoint on close)."""
    target.database.unlink()
    make_db(target.database, rows=5, wal=True)
    app = sqlite3.connect(target.database)  # the app keeps its connection
    app.execute("PRAGMA wal_autocheckpoint=0")
    app.execute("INSERT INTO t VALUES (99)")
    app.commit()
    before = stamps(target.database)
    assert f"{target.database.name}-wal" in before
    _, outcome = run(target)
    assert outcome.result == "created"
    assert stamps(target.database) == before
    copy = sqlite3.connect(target.nas_dir / outcome.file)
    assert copy.execute("SELECT count(*) FROM t").fetchone()[0] == 6  # includes what is still in the WAL
    app.close()


def test_verify_a_good_backup(target):
    _, outcome = run(target)
    path = target.nas_dir / outcome.file
    content = path.read_bytes()
    result = verify_backup(target.nas_dir, outcome.file, target.work_dir)
    assert result.ok, result.problems
    assert result.sha256 == result.sha256_logged
    assert path.read_bytes() == content  # unchanged
    assert temp_files(target.work_dir) == []


def test_verify_finds_a_changed_file(target):
    _, outcome = run(target)
    path = target.nas_dir / outcome.file
    data = bytearray(path.read_bytes())
    data[200] ^= 0xFF
    path.write_bytes(bytes(data))
    result = verify_backup(target.nas_dir, outcome.file, target.work_dir)
    assert not result.ok
    assert "Prüfsumme passt nicht" in result.problems[0]


def test_verify_a_file_missing_in_the_log(target):
    _, outcome = run(target)
    (target.nas_dir / "backups.log").unlink()
    result = verify_backup(target.nas_dir, outcome.file, target.work_dir)
    assert result.problems == ("Die Sicherung fehlt in backups.log.",)


@pytest.mark.parametrize("name", ["../brau-app/x.sqlite3", "backups.log", "20261221T120000Z_v1.2.0.sqlite3"])
def test_verify_unknown_names(target, name):
    with pytest.raises(FileNotFoundError):
        verify_backup(target.nas_dir, name, target.work_dir)


def test_list_skips_broken_lines(target):
    target.nas_dir.mkdir()
    (target.nas_dir / "backups.log").write_text('{"file": "a"}\nbroken\n[]\n{"file": "b"}\n')
    assert [e["file"] for e in list_backups(target.nas_dir)] == ["b", "a"]


# --- the tick over time and restarts

DESCRIPTION = """\
format_version: 1
name: brau-app
title: Brau-App
image: ghcr.io/robert2611/brau-app
default_port: 8081
database: brau.sqlite3
health_check:
  path: /health
"""


@pytest.fixture
def installed(paths):
    files = paths.app_files("brau-app")
    files.data_dir.mkdir(parents=True)
    files.description_file.write_text(DESCRIPTION)
    make_db(files.data_dir / "brau.sqlite3")
    paths.nas_dir.mkdir()
    (paths.nas_dir / MARKER).write_text("")
    config = Config(apps={"brau-app": AppConfig(image="ghcr.io/robert2611/brau-app", installed_version="v1.0.0", port=8081)})
    return config, files


def tick(paths, config, state, now, docker=None):
    store = Store(paths, config, state)
    backup_tick(store, docker or FakeDocker(), now, UTC, lambda app: ComposeProject(app, Path("c"), Path("e")))
    return store.state


def test_tick_backs_up_after_an_hour_of_quiet_also_across_a_restart(paths, installed):
    config, files = installed
    state = tick(paths, config, State(), T0)  # first look: counts as a change
    assert state.apps["brau-app"].first_unsaved_change_at == T0
    state = tick(paths, config, state, T0 + timedelta(minutes=30))
    assert list_backups(paths.nas_app_dir("brau-app")) == []

    state = load_state(paths)  # app-host restarts
    assert state.apps["brau-app"].first_unsaved_change_at == T0
    state = tick(paths, config, state, T0 + timedelta(minutes=60))
    assert len(list_backups(paths.nas_app_dir("brau-app"))) == 1
    assert state.apps["brau-app"].first_unsaved_change_at is None

    make_db(files.data_dir / "brau.sqlite3", rows=2)  # the app writes again
    later = T0 + timedelta(hours=3)
    state = tick(paths, config, state, later)
    assert state.apps["brau-app"].first_unsaved_change_at == later
    state = tick(paths, config, load_state(paths), later + timedelta(minutes=60))
    assert len(list_backups(paths.nas_app_dir("brau-app"))) == 2


def test_tick_uses_the_rule_from_the_ui(paths, installed):
    config, _ = installed
    app = config.apps["brau-app"].model_dump()
    config = Config(apps={"brau-app": AppConfig(**{**app, "backup_override": {"schedule": "manual"}})})
    state = tick(paths, config, State(), T0)
    state = tick(paths, config, state, T0 + timedelta(days=2))
    assert list_backups(paths.nas_app_dir("brau-app")) == []
    assert state.apps["brau-app"].first_unsaved_change_at == T0


def test_tick_retries_after_a_failure(paths, installed):
    config, _ = installed
    (paths.nas_dir / MARKER).unlink()
    state = tick(paths, config, State(), T0)
    state = tick(paths, config, state, T0 + timedelta(minutes=60))
    assert "Marker-Datei" in state.apps["brau-app"].last_error
    (paths.nas_dir / MARKER).write_text("")
    state = tick(paths, config, state, T0 + timedelta(minutes=70))
    assert list_backups(paths.nas_app_dir("brau-app")) == []  # not yet: retry after 15 minutes
    state = tick(paths, config, state, T0 + timedelta(minutes=75))
    assert len(list_backups(paths.nas_app_dir("brau-app"))) == 1
    assert state.apps["brau-app"].last_error is None


def test_tick_with_an_unreadable_description(paths, installed):
    config, files = installed
    files.description_file.write_text("format_version: 99\n")
    state = tick(paths, config, State(), T0)
    assert "Beschreibungsdatei" in state.apps["brau-app"].last_error


def test_a_failing_export_does_not_bypass_the_rule(paths, installed):
    """A failed export is shown, but the database backup succeeded: later
    changes still wait for the rule instead of being retried after 15 minutes."""
    config, files = installed
    files.description_file.write_text(DESCRIPTION + "export_command: [python, /app/export.py]\n")
    docker = FakeDocker(exec_results={EXPORT: CommandResult(EXPORT, 1, b"", b"Traceback")})
    state = tick(paths, config, State(), T0, docker)
    state = tick(paths, config, state, T0 + timedelta(minutes=60), docker)
    assert len(list_backups(paths.nas_app_dir("brau-app"))) == 1
    assert "Exit-Code 1" in state.apps["brau-app"].export_error

    make_db(files.data_dir / "brau.sqlite3", rows=2)
    state = tick(paths, config, state, T0 + timedelta(minutes=70), docker)
    state = tick(paths, config, state, T0 + timedelta(minutes=90), docker)
    assert len(list_backups(paths.nas_app_dir("brau-app"))) == 1  # quiet hour not over
    state = tick(paths, config, state, T0 + timedelta(minutes=130), docker)
    assert len(list_backups(paths.nas_app_dir("brau-app"))) == 2
