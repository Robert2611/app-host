"""config.json: the apps app-host manages and their settings.

It is everything needed to rebuild the VM and is backed up to the NAS, so it
never holds credentials: those stay in secrets.env and in the .env of each app.
"""

import json
import re
from collections.abc import Mapping
from typing import Literal

from app_host_client import AppDescription, BackupRule, DescriptionError, parse_backup_rule
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .files import write_json_atomic
from .paths import Paths

APP_NAME_PATTERN = r"^[a-z][a-z0-9-]{0,39}$"
VERSION_PATTERN = r"^v[0-9]+\.[0-9]+\.[0-9]+$"


class ConfigError(Exception):
    """config.json can't be read. app-host doesn't start rather than lose the apps."""


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    image: str
    installed_version: str = Field(pattern=VERSION_PATTERN)
    port: int = Field(ge=1024, le=65535)
    auto_update: bool = False
    # same form as the backup field of app.yaml; None: the rule of the app applies
    backup_override: dict | None = None
    # only settings that are not secret, see public_settings()
    settings: dict[str, str] = Field(default_factory=dict)

    @field_validator("backup_override")
    @classmethod
    def _check_backup_override(cls, value):
        if value is not None:
            try:
                parse_backup_rule(value)
            except DescriptionError as e:
                raise ValueError(str(e)) from None
        return value

    @classmethod
    def from_description(
        cls,
        description: AppDescription,
        version: str,
        port: int,
        values: Mapping[str, str],
        auto_update: bool = False,
        backup_override: dict | None = None,
    ) -> "AppConfig":
        """The way to create the configuration of an app: settings always go
        through public_settings(), so secret ones never reach config.json."""
        return cls(
            image=description.image,
            installed_version=version,
            port=port,
            auto_update=auto_update,
            backup_override=backup_override,
            settings=public_settings(description, values),
        )

    def backup_rule(self, description: AppDescription) -> BackupRule:
        """The override from the UI wins over the rule in app.yaml."""
        if self.backup_override is None:
            return description.backup
        return parse_backup_rule(self.backup_override)


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format_version: Literal[1] = 1
    apps: dict[str, AppConfig] = Field(default_factory=dict)

    @field_validator("apps")
    @classmethod
    def _check_app_names(cls, apps):
        for name in apps:
            if not re.fullmatch(APP_NAME_PATTERN, name):
                raise ValueError(f"invalid app name {name!r}")
        return apps

    @model_validator(mode="after")
    def _check_ports(self):
        seen: dict[int, str] = {}
        for name, app in self.apps.items():
            if app.port in seen:
                raise ValueError(f"apps {seen[app.port]!r} and {name!r} use the same port {app.port}")
            seen[app.port] = name
        return self


def public_settings(description: AppDescription, values: Mapping[str, str]) -> dict[str, str]:
    """The settings of an app that may go into config.json: every setting
    the description doesn't mark as secret. Unknown names are dropped too,
    so a value can't slip in under a name the description doesn't declare."""
    public = {s.name for s in description.settings if not s.secret}
    return {name: value for name, value in values.items() if name in public}


def load_config(paths: Paths) -> Config:
    """A missing file is an empty configuration (fresh installation).
    A broken file raises ConfigError and is left as it is."""
    try:
        text = paths.config_file.read_text("utf-8")
    except FileNotFoundError:
        return Config()
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read {paths.config_file}: {e}") from e
    try:
        return Config.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValidationError) as e:
        raise ConfigError(f"{paths.config_file} is invalid: {e}") from e


def save_config(paths: Paths, config: Config) -> None:
    paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(paths.config_file, config.model_dump(mode="json"))
