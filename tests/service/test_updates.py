import sqlite3
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app_host.apps import read_env_values
from app_host.backup import MARKER, list_backups
from app_host.config import AppConfig, Config, load_config
from app_host.locks import AppLocks
from app_host.registry import Ghcr
from app_host.state import AppState, State, load_state
from app_host.store import Store
from app_host.updates import (
    UpdateError,
    available_versions,
    is_downgrade,
    prepare_update,
    update_app,
    update_tick,
)

from .test_apps import COMPOSE, DESCRIPTION, IMAGE, VALUES, add, docker_with, http

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
NEW_SETTING = b"""\
  - name: BREWERY_NAME
    label: Name der Brauerei
"""


def description(version_marker=b"", extra=b""):
    return DESCRIPTION.replace(b"title: Brau-App", b"title: Brau-App" + version_marker) + extra


@pytest.fixture
def installed(paths):
    """brau-app v1.0.0 added, with a database and a mounted NAS; v1.1.0 and
    v0.9.0 are available."""
    docker = docker_with()
    docker.images[f"{IMAGE}:v1.1.0"] = {"/app-host/app.yaml": description(b" Neu"), "/app-host/compose.yml": COMPOSE}
    docker.images[f"{IMAGE}:v0.9.0"] = {"/app-host/app.yaml": description(), "/app-host/compose.yml": COMPOSE}
    docker.images[f"{IMAGE}:v2.0.0"] = {"/app-host/app.yaml": description(extra=NEW_SETTING), "/app-host/compose.yml": COMPOSE}
    result = add(paths, docker)
    config = Config(apps={"brau-app": AppConfig(**{**result.config.apps["brau-app"].model_dump(),
                                                   "auto_update": True,
                                                   "backup_override": {"schedule": "manual"}})})
    files = paths.app_files("brau-app")
    db = sqlite3.connect(files.data_dir / "brau.sqlite3")
    db.execute("CREATE TABLE t (x)")
    db.commit()
    db.close()
    paths.nas_dir.mkdir()
    (paths.nas_dir / MARKER).write_text("")
    return config, docker, files


def update(paths, config, docker, version, values=None, status=200, app_state=None):
    plan = prepare_update(paths, config, docker, "brau-app", version)
    store = Store(paths, config, State(apps={"brau-app": app_state or AppState()}))
    return update_app(store, docker, http(status), plan, values, user="999:999", now=lambda: T0)


# --- versions

def test_downgrade():
    assert is_downgrade("v1.10.0", "v1.9.3")
    assert not is_downgrade("v1.9.3", "v1.10.0")
    assert not is_downgrade("v1.0.0", "v1.0.0")


def registry(tags=None, status=200):
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"token": "t"})
        return httpx.Response(status, json={"tags": tags or []})
    return Ghcr(httpx.Client(transport=httpx.MockTransport(answer)))


def test_available_versions():
    app = AppConfig(image=IMAGE, installed_version="v1.0.0", port=8081)
    assert available_versions(registry(["latest", "v1.0.0", "v1.1.0", "sha-abc"]), app) == ["v1.1.0", "v1.0.0"]
    with pytest.raises(UpdateError, match="Versionen ließen sich nicht abrufen"):
        available_versions(registry(status=500), app)


# --- preparing

def test_prepare_finds_new_settings_and_downgrades(paths, installed):
    config, docker, _ = installed
    plan = prepare_update(paths, config, docker, "brau-app", "v2.0.0")
    assert [s.name for s in plan.new_settings] == ["BREWERY_NAME"]
    assert not plan.downgrade
    plan = prepare_update(paths, config, docker, "brau-app", "v0.9.0")
    assert plan.new_settings == ()
    assert plan.downgrade


def test_prepare_refuses_an_image_of_another_app(paths, installed):
    config, docker, _ = installed
    docker.images[f"{IMAGE}:v1.2.0"] = {"/app-host/app.yaml": DESCRIPTION.replace(b"name: brau-app", b"name: other"),
                                        "/app-host/compose.yml": COMPOSE}
    with pytest.raises(UpdateError, match="andere App"):
        prepare_update(paths, config, docker, "brau-app", "v1.2.0")


def test_prepare_with_an_unknown_version(paths, installed):
    config, docker, _ = installed
    with pytest.raises(UpdateError, match="ließ sich nicht laden"):
        prepare_update(paths, config, docker, "brau-app", "v3.0.0")


def test_prepare_writes_nothing(paths, installed):
    config, docker, files = installed
    before = {f: f.read_bytes() for f in (files.description_file, files.env_file, paths.config_file)}
    prepare_update(paths, config, docker, "brau-app", "v2.0.0")
    assert {f: f.read_bytes() for f in before} == before


# --- updating

def test_update_backs_up_first_and_switches_the_version(paths, installed):
    config, docker, files = installed
    result = update(paths, config, docker, "v1.1.0")
    assert result.error is None
    [backup] = list_backups(paths.nas_app_dir("brau-app"))
    assert backup["reason"] == "update"
    assert backup["version"] == "v1.0.0"  # the backup is of the version before
    assert docker.running["brau-app"] == f"{IMAGE}:v1.1.0"
    assert b"Brau-App Neu" in files.description_file.read_bytes()
    saved = load_config(paths).apps["brau-app"]
    assert saved.installed_version == "v1.1.0"
    assert saved.auto_update is True  # kept from the configuration before
    assert saved.backup_override == {"schedule": "manual"}
    assert read_env_values(files.env_file)["BASIC_AUTH_PASSWORD"] == VALUES["BASIC_AUTH_PASSWORD"]
    assert result.app_state.last_backup_file == backup["file"]
    assert result.app_state.update_error is None
    log = files.update_log.read_text()
    assert "Update von brau-app v1.0.0 auf v1.1.0" in log
    assert "Gesund" in log


def test_update_asks_for_new_settings_and_keeps_the_old_ones(paths, installed):
    config, docker, files = installed
    with pytest.raises(UpdateError, match="Name der Brauerei"):
        update(paths, config, docker, "v2.0.0")
    with pytest.raises(UpdateError, match="Unbekannte"):
        update(paths, config, docker, "v2.0.0", {"BREWERY_NAME": "x", "OTHER": "y"})
    with pytest.raises(UpdateError, match="kein '"):
        update(paths, config, docker, "v2.0.0", {"BREWERY_NAME": "x'y"})
    result = update(paths, config, docker, "v2.0.0", {"BREWERY_NAME": "Hausbrauerei"})
    assert result.error is None
    env = read_env_values(files.env_file)
    assert env["BREWERY_NAME"] == "Hausbrauerei"
    assert env["BASIC_AUTH_USER"] == "robert"
    settings = result.config.apps["brau-app"].settings
    assert settings["BREWERY_NAME"] == "Hausbrauerei"
    assert "BASIC_AUTH_PASSWORD" not in settings  # secret: only in .env


def test_failed_backup_stops_the_update(paths, installed):
    config, docker, files = installed
    (paths.nas_dir / MARKER).unlink()
    env_before = files.env_file.read_bytes()
    result = update(paths, config, docker, "v1.1.0")
    assert "Sicherung vor dem Update fehlgeschlagen" in result.error
    assert "NAS nicht eingebunden" in result.error
    assert result.config == config
    assert load_config(paths).apps["brau-app"].installed_version == "v1.0.0"
    assert files.env_file.read_bytes() == env_before
    assert docker.running["brau-app"] == f"{IMAGE}:v1.0.0"
    assert result.app_state.last_error is not None  # the backup failure counts like any other
    assert result.app_state.update_error == result.error
    assert "abgebrochen" in files.update_log.read_text()


def test_failed_start_keeps_the_new_version_without_rollback(paths, installed):
    config, docker, files = installed
    docker.fail_up = True
    result = update(paths, config, docker, "v1.1.0")
    assert "ließ sich nicht starten" in result.error
    assert load_config(paths).apps["brau-app"].installed_version == "v1.1.0"
    assert "port is already allocated" in files.update_log.read_text()


def test_unhealthy_after_the_update(paths, installed):
    config, docker, files = installed
    result = update(paths, config, docker, "v1.1.0", status=500)
    assert "Health-Check" in result.error
    assert result.config.apps["brau-app"].installed_version == "v1.1.0"
    assert "Nicht gesund" in files.update_log.read_text()


def test_update_waits_for_a_running_backup(paths, installed):
    config, docker, _ = installed
    locks = AppLocks()
    plan = prepare_update(paths, config, docker, "brau-app", "v1.1.0")
    results = []
    with locks.hold("brau-app"):  # a backup of the app is running
        worker = threading.Thread(target=lambda: results.append(
            update_app(Store(paths, config), docker, http(), plan, user="999:999", now=lambda: T0, locks=locks)))
        worker.start()
        worker.join(timeout=0.3)
        assert worker.is_alive() and results == []
    worker.join(timeout=5)
    assert results[0].error is None


# --- the tick

def tick(paths, config, state, docker, tags, now=T0):
    store = Store(paths, config, state)
    update_tick(store, docker, http(), registry(tags), now=lambda: now)
    return store.config, store.state


def test_tick_updates_automatically(paths, installed):
    config, docker, _ = installed
    config, _ = tick(paths, config, State(), docker, ["v1.0.0", "v1.1.0"])
    assert config.apps["brau-app"].installed_version == "v1.1.0"
    app_state = load_state(paths).apps["brau-app"]
    assert app_state.latest_version == "v1.1.0"
    assert app_state.versions_checked_at == T0
    assert app_state.update_error is None
    assert len(list_backups(paths.nas_app_dir("brau-app"))) == 1


def test_tick_without_automatic_updates_only_notes_the_version(paths, installed):
    config, docker, _ = installed
    app = config.apps["brau-app"].model_dump()
    config = Config(apps={"brau-app": AppConfig(**{**app, "auto_update": False})})
    config, state = tick(paths, config, State(), docker, ["v1.1.0"])
    assert config.apps["brau-app"].installed_version == "v1.0.0"
    assert state.apps["brau-app"].latest_version == "v1.1.0"


def test_tick_never_downgrades(paths, installed):
    config, docker, _ = installed
    config, _ = tick(paths, config, State(), docker, ["v0.9.0"])
    assert config.apps["brau-app"].installed_version == "v1.0.0"


def test_tick_does_not_ask_for_new_settings(paths, installed):
    config, docker, _ = installed
    config, state = tick(paths, config, State(), docker, ["v2.0.0"])
    assert config.apps["brau-app"].installed_version == "v1.0.0"
    assert "Name der Brauerei" in state.apps["brau-app"].update_error


def test_tick_checks_every_six_hours(paths, installed):
    config, docker, _ = installed
    app = config.apps["brau-app"].model_dump()
    config = Config(apps={"brau-app": AppConfig(**{**app, "auto_update": False})})
    _, state = tick(paths, config, State(), docker, ["v1.0.0"])
    _, state = tick(paths, config, state, docker, ["v1.1.0"], now=T0 + timedelta(hours=5))
    assert state.apps["brau-app"].latest_version == "v1.0.0"
    _, state = tick(paths, config, state, docker, ["v1.1.0"], now=T0 + timedelta(hours=6))
    assert state.apps["brau-app"].latest_version == "v1.1.0"


def test_tick_with_an_unreachable_registry(paths, installed):
    config, docker, _ = installed
    store = Store(paths, config)
    update_tick(store, docker, http(), registry(status=503), now=lambda: T0)
    state = store.state
    assert "Versionen ließen sich nicht abrufen" in state.apps["brau-app"].update_error
    assert state.apps["brau-app"].versions_checked_at == T0
