import json
import stat
from datetime import UTC, datetime, timedelta

from app_host_client import Problem, read_status
from app_host_client.status import versioned_file_name

from app_host.backup import MARKER
from app_host.config import AppConfig, Config
from app_host.state import AppState, State
from app_host.status import default_base_url, status_of, status_tick, write_status
from app_host.store import Store

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
APP = AppConfig(image="ghcr.io/robert2611/brau-app", installed_version="v1.0.0", port=8081)


def store_with(paths, app_state=None, marker=True):
    paths.app_files("brau-app").status_dir.mkdir(parents=True)
    paths.nas_dir.mkdir()
    if marker:
        (paths.nas_dir / MARKER).write_text("")
    return Store(paths, Config(apps={"brau-app": APP}), State(apps={"brau-app": app_state or AppState()}))


def test_status_of():
    state = AppState(last_backup_at=T0 - timedelta(hours=1), last_error="NAS nicht eingebunden",
                     export_error="Export fehlgeschlagen", latest_version="v1.1.0")
    status = status_of("brau-app", APP, state, False, "http://192.168.1.20:8090/", T0)
    assert status.app_host_url == "http://192.168.1.20:8090/apps/brau-app"
    assert status.written_at == T0
    assert status.backup_last_success_at == T0 - timedelta(hours=1)
    assert status.backup_error == "NAS nicht eingebunden"  # not the export error
    assert status.nas_mounted is False
    assert (status.installed_version, status.latest_version) == ("v1.0.0", "v1.1.0")


def test_the_app_reads_what_the_tick_writes(paths):
    store = store_with(paths, AppState(latest_version="v1.1.0"))
    status_tick(store, "http://vm:8090", T0)
    status_dir = paths.app_files("brau-app").status_dir
    assert stat.S_IMODE((status_dir / "status.json").stat().st_mode) == 0o644
    view = read_status(status_dir, now=T0 + timedelta(minutes=1))
    assert view.ok
    assert view.update_available
    assert view.app_host_url == "http://vm:8090/apps/brau-app"


def test_the_app_warns_when_the_ticks_stop(paths):
    store = store_with(paths)
    status_tick(store, "http://vm:8090", T0)
    view = read_status(paths.app_files("brau-app").status_dir, now=T0 + timedelta(minutes=11))
    assert view.problems == (Problem.APP_HOST_UNREACHABLE,)


def test_backup_problems_reach_the_app(paths):
    store = store_with(paths, AppState(last_error="Sicherung fehlgeschlagen: disk I/O error"), marker=False)
    status_tick(store, "http://vm:8090", T0)
    view = read_status(paths.app_files("brau-app").status_dir, now=T0)
    assert view.problems == (Problem.NAS_NOT_MOUNTED, Problem.BACKUP_FAILED)
    assert "disk I/O error" in view.backup_error


def test_older_formats_are_written_too(paths):
    store_with(paths)
    status = status_of("brau-app", APP, AppState(), True, "http://vm:8090", T0)
    write_status(paths, "brau-app", status, older_formats={0: lambda s: {"format_version": 0, "ok": True}})
    status_dir = paths.app_files("brau-app").status_dir
    assert json.loads((status_dir / versioned_file_name(0)).read_text()) == {"format_version": 0, "ok": True}
    assert json.loads((status_dir / "status.json").read_text())["format_version"] == 1


def test_a_failing_app_does_not_stop_the_others(paths):
    store = store_with(paths)
    store.put_app_config("other", AppConfig(image="ghcr.io/robert2611/other", installed_version="v1.0.0", port=8082))
    # "other" has no status folder: writing fails
    status_tick(store, "http://vm:8090", T0)
    assert (paths.app_files("brau-app").status_dir / "status.json").is_file()


def test_default_base_url():
    url = default_base_url(8090)
    assert url.startswith("http://") and url.endswith(":8090")
