import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app_host_client import Problem, StatusFile, read_status
from app_host_client.status import UNREACHABLE, versioned_file_name

NOW = datetime(2026, 12, 20, 14, 5, tzinfo=UTC)


def status(**changes) -> StatusFile:
    fields = dict(
        written_at=NOW - timedelta(minutes=2),
        app_host_url="http://192.168.1.20:8090/apps/brau-app",
        backup_last_success_at=datetime(2026, 12, 20, 12, 41, 10, tzinfo=UTC),
        backup_error=None,
        nas_mounted=True,
        installed_version="v1.4.0",
        latest_version="v1.4.0",
    )
    fields.update(changes)
    return StatusFile(**fields)


def write(folder: Path, data, name="status.json"):
    (folder / name).write_text(data if isinstance(data, str) else json.dumps(data), "utf-8")


def test_round_trip():
    original = status(backup_error="NAS nicht erreichbar", latest_version=None)
    assert StatusFile.from_dict(json.loads(json.dumps(original.to_dict()))) == original


def test_written_format():
    data = status().to_dict()
    assert data["format_version"] == 1
    assert data["written_at"] == "2026-12-20T14:03:00Z"
    assert data["backup"]["last_success_at"] == "2026-12-20T12:41:10Z"


def test_all_fine(tmp_path):
    write(tmp_path, status().to_dict())
    view = read_status(tmp_path, now=NOW)
    assert view.ok
    assert view.problems == ()
    assert view.last_backup_at == datetime(2026, 12, 20, 12, 41, 10, tzinfo=UTC)
    assert not view.update_available
    assert view.app_host_url == "http://192.168.1.20:8090/apps/brau-app"


@pytest.mark.parametrize(("installed", "latest", "available"), [
    ("v1.4.0", "v1.5.0", True),
    ("v1.4.0", "v1.10.0", True),  # compared as numbers, not as text
    ("v1.10.0", "v1.9.0", False),
    ("v2.0.0", "v2.0.0", False),
    ("v2.0.0", None, False),
])
def test_update_available(tmp_path, installed, latest, available):
    write(tmp_path, status(installed_version=installed, latest_version=latest).to_dict())
    view = read_status(tmp_path, now=NOW)
    assert view.update_available is available
    assert view.ok  # a newer version is shown, but it is not a problem


def test_backup_failed_and_nas_not_mounted(tmp_path):
    write(tmp_path, status(backup_error="Integritätsprüfung fehlgeschlagen", nas_mounted=False).to_dict())
    view = read_status(tmp_path, now=NOW)
    assert view.problems == (Problem.NAS_NOT_MOUNTED, Problem.BACKUP_FAILED)
    assert view.backup_error == "Integritätsprüfung fehlgeschlagen"


def test_missing_file_means_unreachable(tmp_path):
    assert read_status(tmp_path, now=NOW) == UNREACHABLE
    assert read_status(tmp_path / "missing", now=NOW) == UNREACHABLE


@pytest.mark.parametrize("content", ["", "{", "[]", json.dumps({"format_version": 1})])
def test_broken_file_means_unreachable(tmp_path, content):
    write(tmp_path, content)
    assert read_status(tmp_path, now=NOW) == UNREACHABLE


def test_old_timestamp_means_unreachable_but_keeps_the_link(tmp_path):
    write(tmp_path, status(written_at=NOW - timedelta(minutes=11), backup_error="x").to_dict())
    view = read_status(tmp_path, now=NOW)
    assert view.problems == (Problem.APP_HOST_UNREACHABLE,)
    assert view.app_host_url == "http://192.168.1.20:8090/apps/brau-app"


def test_max_age_is_inclusive(tmp_path):
    write(tmp_path, status(written_at=NOW - timedelta(minutes=10)).to_dict())
    assert read_status(tmp_path, now=NOW).ok
    assert not read_status(tmp_path, now=NOW, max_age=timedelta(minutes=5)).ok


def test_newer_format_falls_back_to_the_versioned_file(tmp_path):
    write(tmp_path, {"format_version": 2, "something": "new"})
    write(tmp_path, status().to_dict(), versioned_file_name(1))
    assert read_status(tmp_path, now=NOW).ok


def test_newer_format_without_versioned_file_means_unreachable(tmp_path):
    write(tmp_path, {"format_version": 2})
    assert read_status(tmp_path, now=NOW) == UNREACHABLE


def test_view_as_dict_for_the_browser(tmp_path):
    write(tmp_path, status(latest_version="v1.5.0", nas_mounted=False).to_dict())
    assert read_status(tmp_path, now=NOW).to_dict() == {
        "ok": False,
        "problems": ["nas_not_mounted"],
        "backup_error": None,
        "last_backup_at": "2026-12-20T12:41:10Z",
        "installed_version": "v1.4.0",
        "latest_version": "v1.5.0",
        "update_available": True,
        "app_host_url": "http://192.168.1.20:8090/apps/brau-app",
    }


def test_default_now_is_the_current_time(tmp_path):
    write(tmp_path, status(written_at=datetime.now(UTC)).to_dict())
    assert read_status(tmp_path).ok
