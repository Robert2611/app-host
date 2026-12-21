"""Starts the test app with real Docker through DockerCli, as app-host will."""

import json
import socket
from datetime import timedelta

import httpx
import pytest
from app_host_client.description import parse_description_text

from app_host.docker import ComposeProject, DockerCli
from app_host.health import wait_healthy


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def project(tmp_path, test_app_image):
    """Folders and files of the test app as app-host lays them out. The
    permissions of the data folder are only set up properly in step 5."""
    docker = DockerCli()
    files = docker.read_files(test_app_image, ["/app-host/app.yaml", "/app-host/compose.yml"])
    description = parse_description_text(files["/app-host/app.yaml"].decode())

    app_dir = tmp_path / description.name
    data_dir, status_dir = app_dir / "data", app_dir / "status"
    for folder in (data_dir, status_dir):
        folder.mkdir(parents=True)
        folder.chmod(0o777)
    compose_file = app_dir / "compose.yml"
    compose_file.write_bytes(files["/app-host/compose.yml"])
    port = free_port()
    env_file = app_dir / ".env"
    env_file.write_text("\n".join([
        f"APP_IMAGE={test_app_image}",
        f"APP_USER={description.user}",
        f"APP_PORT={port}",
        f"APP_DATA_DIR={data_dir}",
        f"APP_STATUS_DIR={status_dir}",
        "TEST_APP_GREETING=Hallo",
        "TEST_APP_SECRET=geheim",
    ]) + "\n")

    compose = ComposeProject(f"apphost-test-{port}", compose_file, env_file)
    yield docker, compose, description, port, data_dir
    docker.compose_down(compose)


def test_description_from_the_image(project):
    _, _, description, _, _ = project
    assert description.name == "test-app"
    assert description.export_command == ("python", "/app/export.py")


def test_start_reach_health_check_exec_and_stop(project):
    docker, compose, description, port, data_dir = project
    docker.compose_up(compose)
    assert docker.is_running(compose)

    with httpx.Client() as client:
        url = f"http://127.0.0.1:{port}{description.health_check_path}"
        healthy, message = wait_healthy(url, description.health_check_timeout, client)
        assert healthy, message
        client.post(f"http://127.0.0.1:{port}/write").raise_for_status()

    assert (data_dir / str(description.database)).exists()
    export = docker.exec(compose, list(description.export_command))
    assert export.ok, export.output
    assert json.loads(export.stdout) == {"entries": [{"id": 1, "text": "entry"}]}

    docker.compose_down(compose)
    assert not docker.is_running(compose)


def test_health_check_of_a_stopped_app_fails(project):
    _, _, _, port, _ = project
    with httpx.Client() as client:
        healthy, message = wait_healthy(f"http://127.0.0.1:{port}/health", timedelta(seconds=2), client, interval=0.5)
    assert not healthy
    assert "not healthy after 2 s" in message
