import pytest

from app_host.credentials import Secrets, SecretsError, load_secrets, parse_env


def write(paths, text):
    paths.secrets_file.write_text(text, "utf-8")


def test_load(paths):
    write(paths, "# written by install.sh\n\nAPP_HOST_PASSWORD_HASH=scrypt$abc=\nGHCR_USER=robert\nGHCR_TOKEN=ghp_x=y\nNAS_PASSWORD=ignored\n")
    assert load_secrets(paths) == Secrets(password_hash="scrypt$abc=", ghcr_user="robert", ghcr_token="ghp_x=y")


def test_optional_values(paths):
    write(paths, "APP_HOST_PASSWORD_HASH=h\nGHCR_TOKEN=\n")
    assert load_secrets(paths) == Secrets(password_hash="h")


def test_missing_file(paths):
    with pytest.raises(SecretsError, match="missing; run install.sh"):
        load_secrets(paths)


def test_missing_password_hash(paths):
    write(paths, "GHCR_TOKEN=t\n")
    with pytest.raises(SecretsError, match="no APP_HOST_PASSWORD_HASH"):
        load_secrets(paths)


def test_malformed_line_does_not_show_the_value(paths):
    write(paths, "APP_HOST_PASSWORD_HASH=h\nGHCR_TOKEN supersecret\n")
    with pytest.raises(SecretsError) as error:
        load_secrets(paths)
    assert "line 2" in str(error.value)
    assert "supersecret" not in str(error.value)


def test_repr_hides_secrets():
    text = repr(Secrets(password_hash="hash123", ghcr_user="robert", ghcr_token="tok456"))
    assert "hash123" not in text and "tok456" not in text
    assert "robert" in text


def test_parse_env_keeps_value_as_is():
    assert parse_env("A= x=y \n") == {"A": "x=y"}


def test_user_name(paths):
    write(paths, "APP_HOST_PASSWORD_HASH=h\n")
    assert load_secrets(paths).user == "admin"
    write(paths, "APP_HOST_PASSWORD_HASH=h\nAPP_HOST_USER=robert\n")
    assert load_secrets(paths).user == "robert"
