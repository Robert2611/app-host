"""secrets.env: the credentials of app-host itself.

install.sh writes it (root:app-host, 0640) and app-host only reads it. It is
never backed up: after a rebuild, install.sh asks for the values again.
Error messages never contain a value.
"""

from dataclasses import dataclass, field

from .paths import Paths

USER = "APP_HOST_USER"
PASSWORD_HASH = "APP_HOST_PASSWORD_HASH"
DEFAULT_USER = "admin"
GHCR_USER = "GHCR_USER"
GHCR_TOKEN = "GHCR_TOKEN"


class SecretsError(Exception):
    pass


@dataclass(frozen=True)
class Secrets:
    password_hash: str = field(repr=False)
    user: str = DEFAULT_USER  # user name of the UI
    ghcr_user: str | None = None
    ghcr_token: str | None = field(default=None, repr=False)


def parse_env(text: str) -> dict[str, str]:
    """KEY=VALUE per line; blank lines and lines starting with # are skipped.
    The value is taken as it is, without quotes or escapes."""
    values = {}
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, sep, value = stripped.partition("=")
        key = key.strip()
        if not sep or not key.isidentifier():
            raise SecretsError(f"line {number} is not KEY=VALUE")
        values[key] = value.strip()
    return values


def load_secrets(paths: Paths) -> Secrets:
    path = paths.secrets_file
    try:
        text = path.read_text("utf-8")
    except FileNotFoundError:
        raise SecretsError(f"{path} is missing; run install.sh") from None
    except (OSError, UnicodeDecodeError) as e:
        raise SecretsError(f"cannot read {path}: {e.__class__.__name__}") from None
    try:
        values = parse_env(text)
    except SecretsError as e:
        raise SecretsError(f"{path}: {e}") from None
    if not values.get(PASSWORD_HASH):
        raise SecretsError(f"{path} has no {PASSWORD_HASH}; run install.sh")
    return Secrets(
        password_hash=values[PASSWORD_HASH],
        user=values.get(USER) or DEFAULT_USER,
        ghcr_user=values.get(GHCR_USER) or None,
        ghcr_token=values.get(GHCR_TOKEN) or None,
    )
