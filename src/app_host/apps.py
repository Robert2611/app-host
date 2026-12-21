"""Adding an app: pull its image, read its description, ask for its settings,
lay out its folders, start it and enter it in config.json.

Adding is two steps because the settings to ask for are only known from the
description inside the image: inspect_image() first, add_app() once the
user has filled in the settings.

Messages of AddAppError are shown in the UI and therefore German.
"""

import os
import re
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from app_host_client import AppDescription, DescriptionError
from app_host_client.description import parse_description_text

from .commands import CommandError
from .config import VERSION_PATTERN, AppConfig, Config, save_config
from .docker import ComposeProject, Docker
from .files import write_atomic
from .health import wait_healthy
from .paths import AppFiles, Paths

DESCRIPTION_IN_IMAGE = "/app-host/app.yaml"
COMPOSE_IN_IMAGE = "/app-host/compose.yml"
IMAGE_PATTERN = r"^ghcr\.io(/[a-z0-9]+([._-][a-z0-9]+)*)+$"

# characters that would break the .env file or let a value escape its quotes
FORBIDDEN_IN_SETTINGS = ("\n", "\r", "\0", "'")


class AddAppError(Exception):
    """Adding the app failed. The message is for the UI, output holds the
    output of the failed command, if any."""

    def __init__(self, message: str, output: str = ""):
        super().__init__(message)
        self.output = output


@dataclass(frozen=True)
class ImageInfo:
    """What app-host read from the image of an app before adding it."""

    image_ref: str
    version: str
    digest: str
    description: AppDescription
    description_text: bytes
    compose_text: bytes


@dataclass(frozen=True)
class AddResult:
    config: Config
    healthy: bool
    log: str


def image_ref(image: str, version: str) -> str:
    return f"{image}:{version}"


def inspect_image(docker: Docker, image: str, version: str, pull: bool = True) -> ImageInfo:
    """Pull the image and read app.yaml and compose.yml out of it.

    pull=False uses an image that is already there; the integration tests
    build the test app locally and never push it.
    """
    if not re.fullmatch(IMAGE_PATTERN, image):
        raise AddAppError(f"„{image}“ ist kein Image auf ghcr.io (z. B. ghcr.io/robert2611/brau-app).")
    if not re.fullmatch(VERSION_PATTERN, version):
        raise AddAppError(f"„{version}“ ist keine Release-Version (z. B. v1.4.0).")
    ref = image_ref(image, version)
    try:
        if pull:
            docker.pull(ref)
        files = docker.read_files(ref, [DESCRIPTION_IN_IMAGE, COMPOSE_IN_IMAGE])
        digest = docker.image_digest(ref)
    except CommandError as e:
        raise AddAppError(f"Das Image {ref} ließ sich nicht laden.", e.result.output) from e
    try:
        description = parse_description_text(files[DESCRIPTION_IN_IMAGE].decode("utf-8"))
    except (DescriptionError, UnicodeDecodeError) as e:
        raise AddAppError(f"Die Beschreibungsdatei im Image {ref} ist ungültig.", str(e)) from e
    if description.image != image:
        raise AddAppError(f"Die Beschreibungsdatei im Image nennt ein anderes Image: {description.image}.")
    return ImageInfo(ref, version, digest, description, files[DESCRIPTION_IN_IMAGE], files[COMPOSE_IN_IMAGE])


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


def check_add(config: Config, info: ImageInfo, port: int, values: Mapping[str, str],
              port_free: Callable[[int], bool] = port_is_free) -> None:
    """Everything that can be checked before anything is written."""
    description = info.description
    if description.name in config.apps:
        raise AddAppError(f"Die App „{description.name}“ ist schon aufgenommen.")
    if not 1024 <= port <= 65535:
        raise AddAppError("Der Port muss zwischen 1024 und 65535 liegen.")
    for name, app in config.apps.items():
        if app.port == port:
            raise AddAppError(f"Port {port} nutzt schon die App „{name}“.")
    if not port_free(port):
        raise AddAppError(f"Port {port} ist auf der VM schon belegt.")
    declared = {s.name: s for s in description.settings}
    unknown = sorted(set(values) - set(declared))
    if unknown:
        raise AddAppError(f"Unbekannte Einstellungen: {', '.join(unknown)}.")
    for setting in description.settings:
        if setting.name not in values:
            raise AddAppError(f"Die Einstellung „{setting.label}“ fehlt.")
        if any(c in values[setting.name] for c in FORBIDDEN_IN_SETTINGS):
            raise AddAppError(f"Die Einstellung „{setting.label}“ darf keine Zeilenumbrüche und kein ' enthalten.")


def env_file_text(info: ImageInfo, files: AppFiles, port: int, values: Mapping[str, str], user: str) -> str:
    """The .env of an app. Values are in single quotes, which docker compose
    takes literally: no ${...} interpolation inside them."""
    entries = {
        "APP_IMAGE": info.image_ref,
        "APP_USER": user,
        "APP_PORT": str(port),
        "APP_DATA_DIR": str(files.data_dir),
        "APP_STATUS_DIR": str(files.status_dir),
        **{s.name: values[s.name] for s in info.description.settings},
    }
    return "".join(f"{name}='{value}'\n" for name, value in entries.items())


def read_env_values(path) -> dict[str, str]:
    """The values in a .env written by env_file_text()."""
    values = {}
    for line in path.read_text("utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep and len(value) >= 2 and value[0] == value[-1] == "'":
            values[name] = value[1:-1]
    return values


def compose_project(name: str, files: AppFiles) -> ComposeProject:
    return ComposeProject(name, files.compose_file, files.env_file)


def add_app(
    paths: Paths,
    config: Config,
    docker: Docker,
    http: httpx.Client,
    info: ImageInfo,
    port: int,
    values: Mapping[str, str],
    auto_update: bool = False,
    user: str | None = None,
    port_free: Callable[[int], bool] = port_is_free,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AddResult:
    """Lay out the folders, start the app, wait for its health check and
    enter it in config.json.

    Once the app was started it is entered in config.json even if it isn't
    healthy, so it stays managed; the result says how it went. If it can't
    be started, nothing is entered and its containers are removed. Its
    folders stay, an existing data folder is never touched.
    """
    check_add(config, info, port, values, port_free)
    description = info.description
    files = paths.app_files(description.name)
    user = user or f"{os.getuid()}:{os.getgid()}"
    log = [f"{now().isoformat(timespec='seconds')} Aufnahme von {description.name} {info.version} ({info.digest})"]

    try:
        files.root.mkdir(parents=True, exist_ok=True)
        for folder, mode in ((files.root, 0o750), (files.data_dir, 0o700), (files.status_dir, 0o755)):
            folder.mkdir(exist_ok=True)
            folder.chmod(mode)  # mkdir's mode is cut by the umask and ignored for existing folders
    except OSError as e:
        raise AddAppError(f"Der Ordner {e.filename} lässt sich nicht anlegen oder gehört nicht app-host.", str(e)) from e
    write_atomic(files.description_file, info.description_text, mode=0o640)
    write_atomic(files.compose_file, info.compose_text, mode=0o640)
    write_atomic(files.env_file, env_file_text(info, files, port, values, user).encode("utf-8"), mode=0o600)

    project = compose_project(description.name, files)
    try:
        result = docker.compose_up(project)
        log.append(result.output)
    except CommandError as e:
        log.append(e.result.output)
        try:
            docker.compose_down(project)
        except CommandError as down_error:
            log.append(down_error.result.output)
        _write_log(files, log)
        raise AddAppError(f"Die App „{description.title}“ ließ sich nicht starten.", e.result.output) from e

    url = f"http://127.0.0.1:{port}{description.health_check_path}"
    healthy, message = wait_healthy(url, description.health_check_timeout, http)
    log.append(("Gesund: " if healthy else "Nicht gesund: ") + message)

    app_config = AppConfig.from_description(description, info.version, port, values, auto_update)
    # a new Config runs the checks of the model again, model_copy wouldn't
    new_config = Config(format_version=config.format_version, apps={**config.apps, description.name: app_config})
    save_config(paths, new_config)
    _write_log(files, log)
    return AddResult(new_config, healthy, "\n".join(log))


def _write_log(files: AppFiles, lines: list[str]) -> None:
    write_atomic(files.update_log, ("\n".join(line.rstrip("\n") for line in lines) + "\n").encode("utf-8"), mode=0o640)
