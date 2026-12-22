import pytest
from fastapi.testclient import TestClient

from app_host import main as main_module
from app_host.auth import hash_password
from app_host.credentials import SecretsError
from app_host.main import build, check_start

from .web_setup import make_setup


def test_build_reads_secrets_and_config(paths):
    paths.secrets_file.write_text(f"APP_HOST_USER=robert\nAPP_HOST_PASSWORD_HASH={hash_password('geheim123', n=2**10)}\n")
    app = build(paths, 8090)
    client = TestClient(app)  # without "with": the scheduler (real Docker) doesn't start
    assert client.get("/api/apps", auth=("robert", "geheim123")).json() == []
    assert client.get("/api/apps", auth=("admin", "geheim123")).status_code == 401


def test_build_without_secrets(paths):
    with pytest.raises(SecretsError):
        build(paths, 8090)


# --- check-start: what the self-update runs on a new version

def write_secrets(paths):
    paths.secrets_file.write_text(f"APP_HOST_PASSWORD_HASH={hash_password('geheim123', n=2**10)}\n")


def test_check_start(paths):
    make_setup(paths)  # brau-app installed
    write_secrets(paths)
    assert check_start(paths, 8090) == []


def test_check_start_without_secrets(paths):
    [problem] = check_start(paths, 8090)
    assert "secrets.env is missing" in problem


def test_check_start_with_a_broken_config(paths):
    write_secrets(paths)
    paths.config_file.write_text("{")
    [problem] = check_start(paths, 8090)
    assert "config.json" in problem


def test_check_start_with_an_app_yaml_this_version_rejects(paths):
    make_setup(paths)
    write_secrets(paths)
    paths.app_files("brau-app").description_file.write_text("format_version: 99\n")
    [problem] = check_start(paths, 8090)
    assert problem.startswith("brau-app: ")


def test_check_start_with_another_client_version(paths, monkeypatch):
    write_secrets(paths)
    versions = {"app-host": "1.1.0", "app-host-client": "1.0.0"}
    monkeypatch.setattr(main_module.metadata, "version", versions.__getitem__)
    assert check_start(paths, 8090) == ["app-host 1.1.0 needs app-host-client of the same version, found 1.0.0"]


def test_main_check_start(paths, monkeypatch, capsys):
    monkeypatch.setattr(main_module, "Paths", lambda: paths)
    with pytest.raises(SystemExit) as exit:
        main_module.main(["--check-start"])
    assert exit.value.code == 1
    assert "check-start: " in capsys.readouterr().err
    write_secrets(paths)
    with pytest.raises(SystemExit) as exit:
        main_module.main(["--check-start"])
    assert exit.value.code == 0
