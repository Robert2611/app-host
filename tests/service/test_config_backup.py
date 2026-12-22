import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app_host.backup import MARKER, BackupError, list_backups
from app_host.config_backup import ConfigBackup, backup_config

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture
def nas(paths):
    paths.nas_dir.mkdir()
    (paths.nas_dir / MARKER).write_text("")
    return paths.nas_dir / "app-host"


def write_config(paths, port=8081):
    paths.config_file.write_text(json.dumps({"format_version": 1, "apps": {"brau-app": {
        "image": "ghcr.io/robert2611/brau-app", "installed_version": "v1.0.0", "port": port}}}))


def files(folder):
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_backup_config(paths, nas):
    write_config(paths)
    assert backup_config(paths, T0) == "20261221T120000Z_config.json"
    assert (nas / "20261221T120000Z_config.json").read_bytes() == paths.config_file.read_bytes()
    assert (nas / "20261221T120000Z_config.json").stat().st_mode & 0o777 == 0o640
    [entry] = list_backups(nas)
    assert entry["file"] == "20261221T120000Z_config.json"
    assert entry["size"] == len(paths.config_file.read_bytes())
    assert entry["created_at"] == "2026-12-21T12:00:00+00:00"
    assert len(entry["sha256"]) == 64
    assert "app_host_version" in entry


def test_unchanged_config_is_not_copied_again(paths, nas):
    write_config(paths)
    backup_config(paths, T0)
    assert backup_config(paths, T0 + timedelta(days=1)) is None
    write_config(paths, port=8085)
    assert backup_config(paths, T0 + timedelta(days=2)) == "20261223T120000Z_config.json"
    assert len(files(nas)) == 3  # two copies and backups.log


def test_never_overwrites_a_copy(paths, nas):
    write_config(paths)
    backup_config(paths, T0)
    write_config(paths, port=8085)
    assert backup_config(paths, T0) == "20261221T120000Z_2_config.json"


def test_without_config(paths, nas):
    assert backup_config(paths, T0) is None
    assert files(nas) == []


def test_without_the_nas_marker(paths):
    write_config(paths)
    paths.nas_dir.mkdir()
    with pytest.raises(BackupError, match="NAS ist nicht eingebunden"):
        backup_config(paths, T0)
    assert files(paths.nas_dir) == []  # nothing lands on the local disk


def test_once_a_day_in_local_time(paths, nas):
    write_config(paths)
    job = ConfigBackup(paths)
    job.tick(T0, BERLIN)
    write_config(paths, port=8085)
    job.tick(T0 + timedelta(hours=10), BERLIN)  # 23:00 in Berlin, same day
    assert len(list_backups(nas)) == 1
    job.tick(T0 + timedelta(hours=11), BERLIN)  # 00:00 in Berlin, next day
    assert len(list_backups(nas)) == 2
    assert job.last_file == "20261221T230000Z_config.json"


def test_failure_is_shown_and_retried_after_15_minutes(paths, nas):
    write_config(paths)
    (paths.nas_dir / MARKER).unlink()
    job = ConfigBackup(paths)
    job.tick(T0, UTC)
    assert "NAS ist nicht eingebunden" in job.error
    (paths.nas_dir / MARKER).write_text("")
    job.tick(T0 + timedelta(minutes=14), UTC)
    assert list_backups(nas) == []
    job.tick(T0 + timedelta(minutes=15), UTC)
    assert job.error is None
    assert len(list_backups(nas)) == 1
    job.tick(T0 + timedelta(minutes=16), UTC)  # done for today
    assert len(list_backups(nas)) == 1
