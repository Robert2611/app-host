from datetime import timedelta
from pathlib import Path, PurePosixPath

import pytest

from app_host_client import DescriptionError, load_description, parse_description
from app_host_client.description import DEFAULT_BACKUP_RULE, BackupRule, parse_description_text

MINIMAL = {
    "format_version": 1,
    "name": "brau-app",
    "title": "Brau-App",
    "image": "ghcr.io/robert2611/brau-app",
    "default_port": 8081,
    "user": "1000:1000",
    "database": "brau.sqlite3",
    "health_check": {"path": "/health"},
}


def with_fields(**fields):
    return {**MINIMAL, **fields}


def issues_of(data) -> list[str]:
    with pytest.raises(DescriptionError) as error:
        parse_description(data)
    return [str(issue) for issue in error.value.issues]


def test_minimal_description_gets_defaults():
    description = parse_description(MINIMAL)
    assert description.name == "brau-app"
    assert description.database == PurePosixPath("brau.sqlite3")
    assert description.health_check_timeout == timedelta(seconds=60)
    assert description.export_command is None
    assert description.settings == ()
    assert description.backup == DEFAULT_BACKUP_RULE
    assert description.backup == BackupRule("on_change", timedelta(hours=1), timedelta(hours=4))


def test_full_description():
    description = parse_description(with_fields(
        database="data/brau.sqlite3",
        health_check={"path": "/health", "timeout": "90s"},
        export_command=["python", "-m", "app.export"],
        settings=[
            {"name": "BASIC_AUTH_USER", "label": "Benutzername"},
            {"name": "BASIC_AUTH_PASSWORD", "label": "Passwort", "secret": True},
        ],
        backup={"schedule": "on_change", "quiet": "30m", "max_delay": "2h"},
    ))
    assert description.health_check_timeout == timedelta(seconds=90)
    assert description.export_command == ("python", "-m", "app.export")
    assert [s.secret for s in description.settings] == [False, True]
    assert description.backup == BackupRule("on_change", timedelta(minutes=30), timedelta(hours=2))


def test_on_change_fills_missing_values_with_defaults():
    description = parse_description(with_fields(backup={"schedule": "on_change", "quiet": "2h"}))
    assert description.backup == BackupRule("on_change", timedelta(hours=2), timedelta(hours=4))


def test_daily_and_manual_backup():
    assert parse_description(with_fields(backup={"schedule": "daily", "time": "03:00"})).backup == BackupRule("daily", time="03:00")
    assert parse_description(with_fields(backup={"schedule": "manual"})).backup == BackupRule("manual")


@pytest.mark.parametrize("version", [None, 2, 0, "1", True])
def test_unknown_or_missing_format_version_is_rejected_first(version):
    data = {k: v for k, v in MINIMAL.items() if k != "format_version"}
    if version is not None:
        data["format_version"] = version
    data["name"] = "Not Valid"  # not reported: the version decides how to read the rest
    [issue] = issues_of(data)
    assert issue.startswith("format_version:")


def test_not_a_mapping():
    assert issues_of(["a"]) == ["the file must contain a mapping of fields"]


def test_missing_required_field():
    data = {k: v for k, v in MINIMAL.items() if k != "image"}
    assert issues_of(data) == ["'image' is a required property"]


def test_unknown_field_is_rejected():
    [issue] = issues_of(with_fields(imgae="x"))
    assert "'imgae' was unexpected" in issue


def test_all_issues_are_reported_with_their_field():
    issues = issues_of(with_fields(name="Brau App", default_port=80, settings=[{"name": "user", "label": "x"}]))
    assert [i.split(":")[0] for i in issues] == ["default_port", "name", "settings[0].name"]


def test_pattern_error_uses_the_description():
    [issue] = issues_of(with_fields(image="docker.io/library/nginx"))
    assert issue.startswith("image: 'docker.io/library/nginx' is not valid: Image without tag")


def test_unquoted_numbers_get_a_hint():
    # YAML 1.1 reads an unquoted 3:30 as the base-60 number 210
    text = "\n".join(f"{k}: {v}" for k, v in MINIMAL.items() if k != "health_check")
    text += "\nhealth_check:\n  path: /health\nbackup:\n  schedule: daily\n  time: 3:30\n"
    with pytest.raises(DescriptionError) as error:
        parse_description_text(text)
    [issue] = [str(i) for i in error.value.issues]
    assert issue == "backup.time: must be a string, got the number 210; put the value in quotes"


def test_wrong_backup_rule_reports_only_its_own_shape():
    assert issues_of(with_fields(backup={"schedule": "daily"})) == ["backup: 'time' is a required property"]
    assert issues_of(with_fields(backup={"schedule": "daily", "time": "25:00"})) == [
        "backup.time: '25:00' is not valid: Time of day as HH:MM, e.g. 03:00"
    ]
    [issue] = issues_of(with_fields(backup={"schedule": "manual", "quiet": "1h"}))
    assert issue.startswith("backup: ") and "'quiet' was unexpected" in issue
    assert issues_of(with_fields(backup={"schedule": "hourly"})) == [
        "backup.schedule: must be one of on_change, daily, manual, got 'hourly'"
    ]
    assert issues_of(with_fields(backup="daily")) == ["backup: must be a mapping with a schedule"]


@pytest.mark.parametrize("duration", ["0h", "1", "1w", "1.5h", "h"])
def test_invalid_durations(duration):
    [issue] = issues_of(with_fields(health_check={"path": "/health", "timeout": duration}))
    assert issue.startswith("health_check.timeout:")


def test_quiet_longer_than_max_delay():
    assert issues_of(with_fields(backup={"schedule": "on_change", "quiet": "5h"})) == [
        "backup: quiet must not be longer than max_delay"
    ]


@pytest.mark.parametrize("database", ["../other/db.sqlite3", "data/../../x", "./db.sqlite3"])
def test_database_must_stay_in_the_data_folder(database):
    [issue] = issues_of(with_fields(database=database))
    assert issue.startswith("database: must stay inside the data folder")


@pytest.mark.parametrize("database", ["/etc/passwd", "data//db", "data/"])
def test_database_must_be_a_relative_path(database):
    [issue] = issues_of(with_fields(database=database))
    assert issue.startswith("database:")


def test_reserved_and_duplicate_settings():
    issues = issues_of(with_fields(settings=[
        {"name": "APP_PORT", "label": "Port"},
        {"name": "TOKEN", "label": "a"},
        {"name": "TOKEN", "label": "b"},
    ]))
    assert issues[0].startswith("settings[0].name: 'APP_PORT' is reserved")
    assert issues[1] == "settings[2].name: 'TOKEN' appears more than once"


def test_invalid_yaml_names_the_line(tmp_path: Path):
    path = tmp_path / "app.yaml"
    path.write_text("name: brau-app\ntitle: [unclosed\n", "utf-8")
    with pytest.raises(DescriptionError) as error:
        load_description(path)
    assert str(error.value).startswith("invalid YAML in line")


def test_missing_file(tmp_path: Path):
    with pytest.raises(DescriptionError) as error:
        load_description(tmp_path / "app.yaml")
    assert str(error.value).startswith("cannot read")


def test_parse_backup_rule_on_its_own():
    from app_host_client import parse_backup_rule

    assert parse_backup_rule({"schedule": "daily", "time": "03:00"}) == BackupRule("daily", time="03:00")
    with pytest.raises(DescriptionError, match="quiet must not be longer"):
        parse_backup_rule({"schedule": "on_change", "quiet": "5h", "max_delay": "1h"})
    with pytest.raises(DescriptionError, match="backup.schedule"):
        parse_backup_rule({"schedule": "weekly"})
