import json

import pytest
from app_host_client import BackupRule, parse_description
from pydantic import ValidationError

from app_host.config import AppConfig, Config, ConfigError, load_config, public_settings, save_config
from app_host.credentials import GHCR_TOKEN, PASSWORD_HASH

DESCRIPTION = parse_description({
    "format_version": 1,
    "name": "brau-app",
    "title": "Brau-App",
    "image": "ghcr.io/robert2611/brau-app",
    "default_port": 8081,
    "database": "brau.sqlite3",
    "health_check": {"path": "/health"},
    "settings": [
        {"name": "BASIC_AUTH_USER", "label": "Benutzername"},
        {"name": "BASIC_AUTH_PASSWORD", "label": "Passwort", "secret": True},
    ],
})


def app(**changes) -> AppConfig:
    fields = dict(image="ghcr.io/robert2611/brau-app", installed_version="v1.0.0", port=8081)
    fields.update(changes)
    return AppConfig(**fields)


def test_missing_file_is_an_empty_configuration(paths):
    assert load_config(paths) == Config()


def test_round_trip(paths):
    config = Config(apps={
        "brau-app": app(auto_update=True, settings={"BASIC_AUTH_USER": "robert"},
                        backup_override={"schedule": "daily", "time": "03:00"}),
        "finanzprognose": app(image="ghcr.io/robert2611/finanzprognose", port=8080),
    })
    save_config(paths, config)
    assert load_config(paths) == config
    assert json.loads(paths.config_file.read_text("utf-8"))["format_version"] == 1


def test_creates_the_folder(tmp_path):
    from app_host.paths import Paths

    paths = Paths(state_dir=tmp_path / "new", etc_dir=tmp_path / "etc", nas_dir=tmp_path / "nas")
    save_config(paths, Config())
    assert load_config(paths) == Config()


@pytest.mark.parametrize("content", ["{", "[]", '{"format_version": 2}', '{"apps": {"Brau App": {}}}', "\xff"])
def test_broken_file_raises_and_stays(paths, content):
    paths.config_file.write_bytes(content.encode("latin-1"))
    with pytest.raises(ConfigError):
        load_config(paths)
    assert paths.config_file.read_bytes() == content.encode("latin-1")


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError):
        AppConfig(image="x", installed_version="v1.0.0", port=8081, password="secret")


def test_two_apps_on_one_port():
    with pytest.raises(ValidationError, match="same port 8081"):
        Config(apps={"a": app(), "b": app()})


@pytest.mark.parametrize("changes", [{"installed_version": "1.0.0"}, {"port": 80}, {"port": 70000}])
def test_invalid_app_values(changes):
    with pytest.raises(ValidationError):
        app(**changes)


def test_invalid_backup_override():
    with pytest.raises(ValidationError, match="'time' is a required property"):
        app(backup_override={"schedule": "daily"})


def test_backup_rule_override_wins():
    assert app().backup_rule(DESCRIPTION) == DESCRIPTION.backup
    assert app(backup_override={"schedule": "manual"}).backup_rule(DESCRIPTION) == BackupRule("manual")


def test_public_settings_drop_secrets_and_unknown_names():
    values = {"BASIC_AUTH_USER": "robert", "BASIC_AUTH_PASSWORD": "geheim", "OTHER": "x"}
    assert public_settings(DESCRIPTION, values) == {"BASIC_AUTH_USER": "robert"}


def test_saved_config_holds_no_credentials(paths):
    values = {"BASIC_AUTH_USER": "robert", "BASIC_AUTH_PASSWORD": "geheim"}
    save_config(paths, Config(apps={"brau-app": app(settings=public_settings(DESCRIPTION, values))}))
    text = paths.config_file.read_text("utf-8")
    assert "geheim" not in text
    # the model has no place for the credentials of app-host either
    for name in (PASSWORD_HASH, GHCR_TOKEN, "password", "token"):
        assert name not in text


def test_abort_while_saving_keeps_the_old_config(paths, monkeypatch):
    from app_host import files

    old = Config(apps={"brau-app": app()})
    save_config(paths, old)

    def fail(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(files.os, "replace", fail)
    with pytest.raises(OSError):
        save_config(paths, Config())
    monkeypatch.undo()
    assert load_config(paths) == old
