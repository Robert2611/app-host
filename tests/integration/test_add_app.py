"""Adds the test app through app-host with real Docker."""

import os

import httpx
import pytest

from app_host.apps import add_app, compose_project, inspect_image
from app_host.config import load_config
from app_host.docker import DockerCli
from app_host.paths import Paths
from app_host.store import Store

from .conftest import TEST_APP_IMAGE
from .test_docker_cli import free_port

SECRET = "ge$heim\"x ${APP_PORT}"


@pytest.fixture
def paths(tmp_path):
    return Paths(state_dir=tmp_path / "var", etc_dir=tmp_path / "etc", nas_dir=tmp_path / "nas")


@pytest.fixture
def added(paths, test_app_image):
    docker = DockerCli()
    info = inspect_image(docker, TEST_APP_IMAGE, "v1.0.0", pull=False)
    port = free_port()
    with httpx.Client() as client:
        result = add_app(Store(paths), docker, client, info, port,
                         {"TEST_APP_GREETING": "Hallo", "TEST_APP_SECRET": SECRET})
    project = compose_project("test-app", paths.app_files("test-app"))
    yield result, docker, project, port
    docker.compose_down(project)


def test_added_app_runs_and_is_entered(paths, added):
    result, docker, project, port = added
    assert result.healthy, result.log
    assert docker.is_running(project)
    assert load_config(paths).apps["test-app"].port == port
    assert load_config(paths).apps["test-app"].settings == {"TEST_APP_GREETING": "Hallo"}


def test_data_belongs_to_the_user_of_app_host(paths, added):
    _, _, _, port = added
    httpx.post(f"http://127.0.0.1:{port}/write").raise_for_status()
    data_dir = paths.app_files("test-app").data_dir
    files = list(data_dir.iterdir())
    assert any(f.name == "test.sqlite3" for f in files)
    for file in files:
        assert (file.stat().st_uid, file.stat().st_gid) == (os.getuid(), os.getgid()), file


def test_settings_reach_the_container_literally(added):
    _, docker, project, _ = added
    result = docker.exec(project, ["printenv", "TEST_APP_SECRET"])
    assert result.ok, result.output
    assert result.stdout.decode().rstrip("\n") == SECRET
