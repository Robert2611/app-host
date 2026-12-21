"""Updates the running test app from v1.0.0 to v1.1.0 with real Docker."""

from datetime import UTC, datetime

import httpx

from app_host.apps import add_app, compose_project, inspect_image
from app_host.backup import MARKER, list_backups, verify_backup
from app_host.config import Config, load_config
from app_host.docker import DockerCli
from app_host.paths import Paths
from app_host.state import AppState
from app_host.updates import prepare_update, update_app

from .conftest import TEST_APP_IMAGE
from .test_docker_cli import free_port


def test_update_to_a_second_version(tmp_path, test_app_image, test_app_image_v2):
    paths = Paths(state_dir=tmp_path / "var", etc_dir=tmp_path / "etc", nas_dir=tmp_path / "nas")
    paths.nas_dir.mkdir()
    (paths.nas_dir / MARKER).write_text("")
    docker = DockerCli()
    project = compose_project("test-app", paths.app_files("test-app"))
    port = free_port()
    with httpx.Client() as client:
        info = inspect_image(docker, TEST_APP_IMAGE, "v1.0.0", pull=False)
        added = add_app(paths, Config(), docker, client, info, port,
                        {"TEST_APP_GREETING": "Hallo", "TEST_APP_SECRET": "geheim"})
        try:
            assert added.healthy, added.log
            for _ in range(3):
                client.post(f"http://127.0.0.1:{port}/write").raise_for_status()

            plan = prepare_update(paths, added.config, docker, "test-app", "v1.1.0", pull=False)
            assert plan.new_settings == ()
            result = update_app(paths, added.config, AppState(), docker, client, plan,
                                now=lambda: datetime.now(UTC))
            assert result.error is None, result.log

            assert docker.exec(project, ["printenv", "TEST_APP_VERSION"]).stdout.decode().strip() == "v1.1.0"
            assert docker.exec(project, ["printenv", "TEST_APP_SECRET"]).stdout.decode().strip() == "geheim"
            assert client.get(f"http://127.0.0.1:{port}/count").text.strip() == "3"  # data kept
            assert load_config(paths).apps["test-app"].installed_version == "v1.1.0"

            nas_dir = paths.nas_app_dir("test-app")
            [backup] = list_backups(nas_dir)
            assert (backup["reason"], backup["version"]) == ("update", "v1.0.0")
            assert verify_backup(nas_dir, backup["file"], tmp_path).ok

            log = paths.app_files("test-app").update_log.read_text()
            assert "auf v1.1.0" in log and "Gesund" in log
        finally:
            docker.compose_down(project)
