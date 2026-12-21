"""Backs up the running test app with real Docker and SQLite."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app_host.apps import add_app, compose_project, inspect_image
from app_host.backup import MARKER, backup_tick, list_backups, verify_backup
from app_host.docker import DockerCli
from app_host.paths import Paths
from app_host.state import State
from app_host.store import Store

from .conftest import TEST_APP_IMAGE
from .test_docker_cli import free_port


@pytest.fixture
def running(tmp_path, test_app_image):
    paths = Paths(state_dir=tmp_path / "var", etc_dir=tmp_path / "etc", nas_dir=tmp_path / "nas")
    paths.nas_dir.mkdir()
    (paths.nas_dir / MARKER).write_text("")
    docker = DockerCli()
    info = inspect_image(docker, TEST_APP_IMAGE, "v1.0.0", pull=False)
    port = free_port()
    with httpx.Client() as client:
        result = add_app(Store(paths), docker, client, info, port,
                         {"TEST_APP_GREETING": "Hallo", "TEST_APP_SECRET": "geheim"})
    assert result.healthy, result.log
    yield paths, result.config, docker, port
    docker.compose_down(compose_project("test-app", paths.app_files("test-app")))


def tick(paths, config, docker, state, now):
    store = Store(paths, config, state)
    backup_tick(store, docker, now, UTC, lambda app: compose_project(app, paths.app_files(app)))
    return store.state


def test_backup_of_the_running_app_by_its_rule(running):
    paths, config, docker, port = running
    for _ in range(3):
        httpx.post(f"http://127.0.0.1:{port}/write").raise_for_status()

    now = datetime.now(UTC)
    state = tick(paths, config, docker, State(), now)
    assert state.apps["test-app"].first_unsaved_change_at == now
    assert list_backups(paths.nas_app_dir("test-app")) == []

    # the test app's rule: on_change with one minute of quiet
    state = tick(paths, config, docker, state, now + timedelta(minutes=1))
    assert state.apps["test-app"].last_error is None
    [entry] = list_backups(paths.nas_app_dir("test-app"))
    assert entry["version"] == "v1.0.0"
    assert entry["reason"] == "on_change"

    result = verify_backup(paths.nas_app_dir("test-app"), entry["file"], paths.app_dir("test-app"))
    assert result.ok, result.problems
    export = json.loads((paths.nas_app_dir("test-app") / entry["export_file"]).read_text())
    assert len(export["entries"]) == 3

    # the app still works after the backup
    httpx.post(f"http://127.0.0.1:{port}/write").raise_for_status()
    assert httpx.get(f"http://127.0.0.1:{port}/count").text == "4"


def test_missing_marker_gives_an_error_and_no_file(running):
    paths, config, docker, port = running
    (paths.nas_dir / MARKER).unlink()
    httpx.post(f"http://127.0.0.1:{port}/write").raise_for_status()
    now = datetime.now(UTC)
    state = tick(paths, config, docker, State(), now)
    state = tick(paths, config, docker, state, now + timedelta(minutes=1))
    assert "Marker-Datei" in state.apps["test-app"].last_error
    assert not paths.nas_app_dir("test-app").exists()
