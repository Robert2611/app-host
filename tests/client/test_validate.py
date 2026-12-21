import subprocess
import sys

from app_host_client.validate import main

VALID = """\
format_version: 1
name: brau-app
title: Brau-App
image: ghcr.io/robert2611/brau-app
default_port: 8081
user: "1000:1000"
database: brau.sqlite3
health_check:
  path: /health
"""


def test_valid_file(tmp_path, capsys):
    path = tmp_path / "app.yaml"
    path.write_text(VALID, "utf-8")
    assert main([str(path)]) == 0
    assert "ok (brau-app, format version 1)" in capsys.readouterr().out


def test_invalid_file_lists_every_issue(tmp_path, capsys):
    path = tmp_path / "app.yaml"
    path.write_text(VALID.replace("8081", "80").replace("name: brau-app", "name: Brau"), "utf-8")
    assert main([str(path)]) == 1
    err = capsys.readouterr().err
    assert "invalid" in err
    assert "  default_port:" in err
    assert "  name:" in err


def test_installed_command(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text(VALID, "utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "app_host_client.validate", str(path)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_description_of_the_test_app_is_valid():
    from pathlib import Path

    path = Path(__file__).parents[1] / "test-app" / "app.yaml"
    assert main([str(path)]) == 0
