import ast
import json
import stat
from pathlib import Path

import httpx
import pytest

from app_host.apps import AddAppError, add_app, check_add, env_file_text, inspect_image
from app_host.config import AppConfig, Config, load_config
from app_host.store import Store

from .fakes import FakeDocker

IMAGE = "ghcr.io/robert2611/brau-app"
DESCRIPTION = b"""\
format_version: 1
name: brau-app
title: Brau-App
image: ghcr.io/robert2611/brau-app
default_port: 8081
database: brau.sqlite3
health_check:
  path: /health
  timeout: 1s
settings:
  - name: BASIC_AUTH_USER
    label: Benutzername
  - name: BASIC_AUTH_PASSWORD
    label: Passwort
    secret: true
"""
COMPOSE = b"services:\n  app:\n    image: ${APP_IMAGE}\n"
VALUES = {"BASIC_AUTH_USER": "robert", "BASIC_AUTH_PASSWORD": "ge$heim\"x"}


def docker_with(description=DESCRIPTION, version="v1.0.0") -> FakeDocker:
    return FakeDocker(images={f"{IMAGE}:{version}": {"/app-host/app.yaml": description, "/app-host/compose.yml": COMPOSE}})


def http(status=200) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status)))


def always_free(_port):
    return True


def add(paths, docker, config=None, values=VALUES, port=8081, status=200):
    info = inspect_image(docker, IMAGE, "v1.0.0")
    return add_app(Store(paths, config or Config()), docker, http(status), info, port, values,
                   user="999:999", port_free=always_free)


def test_inspect_image_pulls_and_reads_the_description():
    docker = docker_with()
    info = inspect_image(docker, IMAGE, "v1.0.0")
    assert docker.pulled == [f"{IMAGE}:v1.0.0"]
    assert info.description.name == "brau-app"
    assert info.compose_text == COMPOSE
    assert info.digest.startswith(f"{IMAGE}@sha256:")


def test_inspect_image_without_pull():
    docker = docker_with()
    inspect_image(docker, IMAGE, "v1.0.0", pull=False)
    assert docker.pulled == []


@pytest.mark.parametrize(("image", "version", "message"), [
    ("docker.io/library/nginx", "v1.0.0", "kein Image auf ghcr.io"),
    (IMAGE, "latest", "keine Release-Version"),
    (IMAGE, "v9.9.9", "ließ sich nicht laden"),
])
def test_inspect_image_errors(image, version, message):
    with pytest.raises(AddAppError, match=message):
        inspect_image(docker_with(), image, version)


def test_invalid_description_in_the_image():
    with pytest.raises(AddAppError, match="ungültig") as error:
        inspect_image(docker_with(b"format_version: 1\nname: x\n"), IMAGE, "v1.0.0")
    assert "'title' is a required property" in error.value.output


def test_description_names_another_image():
    other = DESCRIPTION.replace(b"image: ghcr.io/robert2611/brau-app", b"image: ghcr.io/someone/else")
    with pytest.raises(AddAppError, match="anderes Image"):
        inspect_image(docker_with(other), IMAGE, "v1.0.0")


def test_add_app(paths):
    docker = docker_with()
    result = add(paths, docker)
    assert result.healthy
    assert docker.running == {"brau-app": f"{IMAGE}:v1.0.0"}

    files = paths.app_files("brau-app")
    assert files.description_file.read_bytes() == DESCRIPTION
    assert files.compose_file.read_bytes() == COMPOSE
    assert stat.S_IMODE(files.data_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(files.status_dir.stat().st_mode) == 0o755
    assert stat.S_IMODE(files.env_file.stat().st_mode) == 0o600
    assert "Gesund:" in files.update_log.read_text()

    config = load_config(paths)
    assert config == result.config
    assert config.apps["brau-app"] == AppConfig(
        image=IMAGE, installed_version="v1.0.0", port=8081, settings={"BASIC_AUTH_USER": "robert"})


def test_env_file(paths):
    add(paths, docker_with())
    files = paths.app_files("brau-app")
    assert files.env_file.read_text().splitlines() == [
        f"APP_IMAGE='{IMAGE}:v1.0.0'",
        "APP_USER='999:999'",
        "APP_PORT='8081'",
        f"APP_DATA_DIR='{files.data_dir}'",
        f"APP_STATUS_DIR='{files.status_dir}'",
        "BASIC_AUTH_USER='robert'",
        "BASIC_AUTH_PASSWORD='ge$heim\"x'",
    ]


def test_secret_settings_never_reach_config_json(paths):
    add(paths, docker_with())
    text = paths.config_file.read_text()
    assert "ge$heim" not in text
    assert "BASIC_AUTH_PASSWORD" not in text
    assert "ge$heim" in paths.app_files("brau-app").env_file.read_text()


def test_only_the_factory_creates_app_configs_with_settings():
    """Every AppConfig with settings comes from AppConfig.from_description,
    which drops secret settings (review of #3)."""
    src = Path(__file__).parents[2] / "src" / "app_host"
    offenders = []
    for path in src.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "AppConfig":
                offenders.append(f"{path.name}:{node.lineno}")
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) in ("model_copy", "model_construct"):
                offenders.append(f"{path.name}:{node.lineno}")
    # the only direct construction is the factory itself in config.py, as cls(...)
    assert offenders == []


def test_unhealthy_app_is_entered_anyway(paths):
    result = add(paths, docker_with(), status=503)
    assert not result.healthy
    assert "brau-app" in load_config(paths).apps
    assert "Nicht gesund:" in result.log


def test_app_that_does_not_start_is_not_entered(paths):
    docker = docker_with()
    docker.fail_up = True
    with pytest.raises(AddAppError, match="ließ sich nicht starten") as error:
        add(paths, docker)
    assert "port is already allocated" in error.value.output
    assert load_config(paths) == Config()
    assert docker.running == {}
    assert "port is already allocated" in paths.app_files("brau-app").update_log.read_text()


def test_existing_data_is_kept(paths):
    files = paths.app_files("brau-app")
    files.data_dir.mkdir(parents=True)
    (files.data_dir / "brau.sqlite3").write_bytes(b"restored from the NAS")
    add(paths, docker_with())
    assert (files.data_dir / "brau.sqlite3").read_bytes() == b"restored from the NAS"


def test_other_apps_stay_in_the_config(paths):
    other = AppConfig(image="ghcr.io/robert2611/finanzprognose", installed_version="v2.0.0", port=8080)
    result = add(paths, docker_with(), config=Config(apps={"finanzprognose": other}))
    assert set(load_config(paths).apps) == {"finanzprognose", "brau-app"}
    assert result.config.apps["finanzprognose"] == other


def info():
    return inspect_image(docker_with(), IMAGE, "v1.0.0")


@pytest.mark.parametrize(("config", "port", "values", "message"), [
    (Config(apps={"brau-app": AppConfig(image=IMAGE, installed_version="v1.0.0", port=9000)}), 8081, VALUES, "schon aufgenommen"),
    (Config(apps={"x": AppConfig(image=IMAGE, installed_version="v1.0.0", port=8081)}), 8081, VALUES, "nutzt schon die App „x“"),
    (Config(), 80, VALUES, "zwischen 1024 und 65535"),
    (Config(), 8081, {"BASIC_AUTH_USER": "robert"}, "„Passwort“ fehlt"),
    (Config(), 8081, {**VALUES, "OTHER": "x"}, "Unbekannte Einstellungen: OTHER"),
    (Config(), 8081, {**VALUES, "BASIC_AUTH_PASSWORD": "a\nAPP_PORT=1"}, "keine Zeilenumbrüche"),
    (Config(), 8081, {**VALUES, "BASIC_AUTH_PASSWORD": "it's"}, "kein '"),
])
def test_check_add(config, port, values, message):
    with pytest.raises(AddAppError, match=message):
        check_add(config, info(), port, values, port_free=always_free)


def test_port_in_use_on_the_vm():
    with pytest.raises(AddAppError, match="auf der VM schon belegt"):
        check_add(Config(), info(), 8081, VALUES, port_free=lambda port: False)


def test_nothing_is_written_when_the_check_fails(paths):
    with pytest.raises(AddAppError):
        add(paths, docker_with(), values={})
    assert not paths.app_dir("brau-app").exists()
    assert not paths.config_file.exists()
