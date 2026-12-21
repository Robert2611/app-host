"""The test app reads the status file app-host writes and its page shows the
warning once app-host stops writing it."""

from datetime import UTC, datetime, timedelta

import httpx

from app_host.apps import add_app, compose_project, inspect_image
from app_host.backup import MARKER
from app_host.docker import DockerCli
from app_host.paths import Paths
from app_host.status import status_tick
from app_host.store import Store

from .conftest import TEST_APP_IMAGE
from .test_docker_cli import free_port


def test_the_app_warns_when_app_host_stops(tmp_path, test_app_image, page):
    paths = Paths(state_dir=tmp_path / "var", etc_dir=tmp_path / "etc", nas_dir=tmp_path / "nas")
    paths.nas_dir.mkdir()
    (paths.nas_dir / MARKER).write_text("")
    store = Store(paths)
    docker = DockerCli()
    port = free_port()
    with httpx.Client() as client:
        info = inspect_image(docker, TEST_APP_IMAGE, "v1.0.0", pull=False)
        added = add_app(store, docker, client, info, port, {"TEST_APP_GREETING": "Hallo", "TEST_APP_SECRET": "x"})
    project = compose_project("test-app", paths.app_files("test-app"))
    try:
        assert added.healthy, added.log
        url = f"http://127.0.0.1:{port}"

        # before the first status file: app-host counts as unreachable
        assert httpx.get(f"{url}/app-host-status").json()["problems"] == ["app_host_unreachable"]

        status_tick(store, "http://vm:8090", datetime.now(UTC))
        status = httpx.get(f"{url}/app-host-status").json()
        assert status["ok"], status
        assert status["app_host_url"] == "http://vm:8090/apps/test-app"
        page.goto(f"{url}/")
        page.wait_for_function("document.querySelector('app-host-warning')?.hasAttribute('ok')")

        # app-host stopped 11 minutes ago: its last status file is stale
        status_tick(store, "http://vm:8090", datetime.now(UTC) - timedelta(minutes=11))
        assert httpx.get(f"{url}/app-host-status").json()["problems"] == ["app_host_unreachable"]
        page.reload()
        alert = page.get_by_role("alert")
        alert.wait_for()
        assert "app-host ist nicht erreichbar" in alert.inner_text()
        assert page.get_by_role("link", name="app-host öffnen").get_attribute("href") == "http://vm:8090/apps/test-app"
    finally:
        docker.compose_down(project)
