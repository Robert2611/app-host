"""Updating an app to another version of its image.

Two steps like adding: prepare_update() pulls the image, reads its
description and finds the settings the new version needs in addition;
update_app() runs once the user has filled them in. update_tick() looks for
new versions every 6 hours and updates the apps with automatic updates on.

Messages of UpdateError and of the results are shown in the UI and
therefore German.
"""

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from app_host_client import DescriptionError
from app_host_client.description import Setting

from .apps import (
    FORBIDDEN_IN_SETTINGS,
    AddAppError,
    ImageInfo,
    compose_project,
    env_file_text,
    inspect_image,
    read_env_values,
)
from .backup import run_backup, target_for
from .backup_rules import Reason
from .commands import CommandError
from .config import AppConfig, Config
from .docker import Docker
from .files import write_atomic
from .health import wait_healthy
from .locks import LOCKS, AppLocks
from .paths import AppFiles, Paths
from .registry import Ghcr, RegistryError, version_key
from .state import AppState, with_changes
from .store import Store

log = logging.getLogger(__name__)

CHECK_INTERVAL = timedelta(hours=6)


class UpdateError(Exception):
    """The update can't start. The message is for the UI, output holds the
    output of the failed command, if any."""

    def __init__(self, message: str, output: str = ""):
        super().__init__(message)
        self.output = output


@dataclass(frozen=True)
class UpdatePlan:
    app: str
    info: ImageInfo
    installed_version: str
    new_settings: tuple[Setting, ...]  # declared by the new version, not yet in .env

    @property
    def downgrade(self) -> bool:
        return is_downgrade(self.installed_version, self.info.version)


@dataclass(frozen=True)
class UpdateResult:
    config: Config
    app_state: AppState
    error: str | None  # None: the new version runs and is healthy
    log: str


def is_downgrade(installed: str, target: str) -> bool:
    return version_key(target) < version_key(installed)


def available_versions(registry: Ghcr, app_config: AppConfig) -> list[str]:
    """Release versions of the app's image, newest first."""
    try:
        return registry.versions(app_config.image)
    except RegistryError as e:
        raise UpdateError(f"Die Versionen ließen sich nicht abrufen: {e}") from e


def prepare_update(paths: Paths, config: Config, docker: Docker, app: str, version: str,
                   pull: bool = True) -> UpdatePlan:
    """Pull the version and read what it needs. Writes nothing of the app,
    so it runs without the lock of the app."""
    if app not in config.apps:
        raise UpdateError(f"Die App „{app}“ ist nicht aufgenommen.")
    app_config = config.apps[app]
    try:
        info = inspect_image(docker, app_config.image, version, pull)
    except AddAppError as e:
        raise UpdateError(str(e), e.output) from e
    if info.description.name != app:
        raise UpdateError(f"Die Beschreibungsdatei im Image nennt eine andere App: {info.description.name}.")
    try:
        existing = read_env_values(paths.app_files(app).env_file)
    except OSError as e:
        raise UpdateError(f"Die Datei {e.filename} der App ist nicht lesbar.", str(e)) from e
    new_settings = tuple(s for s in info.description.settings if s.name not in existing)
    return UpdatePlan(app, info, app_config.installed_version, new_settings)


def check_values(plan: UpdatePlan, values: Mapping[str, str]) -> None:
    unknown = sorted(set(values) - {s.name for s in plan.new_settings})
    if unknown:
        raise UpdateError(f"Unbekannte Einstellungen: {', '.join(unknown)}.")
    for setting in plan.new_settings:
        if setting.name not in values:
            raise UpdateError(f"Die neue Einstellung „{setting.label}“ fehlt.")
        if any(c in values[setting.name] for c in FORBIDDEN_IN_SETTINGS):
            raise UpdateError(f"Die Einstellung „{setting.label}“ darf keine Zeilenumbrüche und kein ' enthalten.")


def update_app(
    store: Store,
    docker: Docker,
    http: httpx.Client,
    plan: UpdatePlan,
    values: Mapping[str, str] | None = None,
    user: str | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    locks: AppLocks = LOCKS,
    progress: Callable[[str], None] = lambda step: None,
) -> UpdateResult:
    """Back up, switch the app to the new version, start it and wait for its
    health check. values holds the new settings of the plan.

    A failed backup stops the update before anything changed. Once the new
    files are written there is no rollback: the new version is entered in
    config.json even if it doesn't start, and the error and log say why.
    """
    values = values or {}
    check_values(plan, values)
    app = plan.app
    info = plan.info
    paths = store.paths
    progress("Warten auf andere Aktionen dieser App")
    with locks.hold(app):
        config = store.config
        if app not in config.apps:
            raise UpdateError(f"Die App „{app}“ ist nicht aufgenommen.")
        app_config = config.apps[app]
        app_state = store.app_state(app)
        files = paths.app_files(app)
        project = compose_project(app, files)
        started = now().isoformat(timespec="seconds")
        lines = [f"{started} Update von {app} {app_config.installed_version} auf {info.version} ({info.digest})"]

        try:
            target = target_for(paths, config, app, project)
        except (DescriptionError, OSError) as e:
            target, error = None, f"Sicherung vor dem Update fehlgeschlagen: {e}"
        if target is not None:
            progress("Sicherung vor dem Update")
            app_state, outcome = run_backup(target, app_state, Reason.UPDATE, now(), docker)
            store.put_app_state(app, app_state)
            error = None if outcome.ok else f"Sicherung vor dem Update fehlgeschlagen: {outcome.error}"
            if outcome.ok:
                lines.append(f"Sicherung: {outcome.result} {outcome.file or ''}".rstrip())
        if error:
            lines.append(error + " Das Update wurde abgebrochen, die App ist unverändert.")
            return _finish(store, app, config, app_state, files, lines, error)

        try:
            existing = read_env_values(files.env_file)
        except OSError as e:
            error = f"Die Datei {e.filename} der App ist nicht lesbar. Das Update wurde abgebrochen."
            lines.append(error)
            return _finish(store, app, config, app_state, files, lines, error)
        settings = {s.name: existing.get(s.name, values.get(s.name, "")) for s in info.description.settings}
        user = user or f"{os.getuid()}:{os.getgid()}"
        write_atomic(files.description_file, info.description_text, mode=0o640)
        write_atomic(files.compose_file, info.compose_text, mode=0o640)
        env = env_file_text(info, files, app_config.port, settings, user)
        write_atomic(files.env_file, env.encode("utf-8"), mode=0o600)

        new_app_config = AppConfig.from_description(
            info.description, info.version, app_config.port, settings,
            auto_update=app_config.auto_update, backup_override=app_config.backup_override,
        )
        new_config = store.put_app_config(app, new_app_config)

        progress(f"Version {info.version} wird gestartet")
        try:
            lines.append(docker.compose_up(project).output)
        except CommandError as e:
            lines.append(e.result.output)
            error = f"Die neue Version {info.version} ließ sich nicht starten."
            lines.append(error)
            return _finish(store, app, new_config, app_state, files, lines, error)

        url = f"http://127.0.0.1:{app_config.port}{info.description.health_check_path}"
        progress("Warten auf den Health-Check")
        healthy, message = wait_healthy(url, info.description.health_check_timeout, http)
        lines.append(("Gesund: " if healthy else "Nicht gesund: ") + message)
        error = None if healthy else f"Die neue Version {info.version} läuft, aber der Health-Check antwortet nicht."
        return _finish(store, app, new_config, app_state, files, lines, error)


def _finish(store: Store, app: str, config: Config, app_state: AppState, files: AppFiles, lines: list[str],
            error: str | None) -> UpdateResult:
    text = "\n".join(line.rstrip("\n") for line in lines) + "\n"
    write_atomic(files.update_log, text.encode("utf-8"), mode=0o640)
    if error:
        log.error("update of %s: %s", app, error)
    app_state = with_changes(app_state, update_error=error)
    store.put_app_state(app, app_state)
    return UpdateResult(config, app_state, error, text)


def update_tick(
    store: Store,
    docker: Docker,
    http: httpx.Client,
    registry: Ghcr,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    locks: AppLocks = LOCKS,
    pull: bool = True,
) -> None:
    """Called regularly: look for new versions of each app every 6 hours and
    update the apps with automatic updates on. An automatic update never
    asks for settings: if the new version needs new ones, it waits for the
    user and says so."""
    for app in store.config.apps:
        checked = store.app_state(app).versions_checked_at
        if checked is not None and now() - checked < CHECK_INTERVAL:
            continue
        app_config = store.config.apps[app]
        try:
            versions = available_versions(registry, app_config)
        except UpdateError as e:
            _note(store, locks, app, versions_checked_at=now(), update_error=str(e))
            continue
        latest = versions[0] if versions else None
        _note(store, locks, app, latest_version=latest, versions_checked_at=now(), update_error=None)
        if (app_config.auto_update and latest is not None
                and version_key(latest) > version_key(app_config.installed_version)):
            _auto_update(store, docker, http, app, latest, now, locks, pull)


def _note(store: Store, locks: AppLocks, app: str, **changes) -> None:
    """Change fields of the state of an app. Under the lock of the app, so a
    backup running meanwhile can't lose its own changes to the state."""
    with locks.hold(app):
        store.put_app_state(app, with_changes(store.app_state(app), **changes))


def _auto_update(store: Store, docker: Docker, http: httpx.Client, app: str, version: str,
                 now: Callable[[], datetime], locks: AppLocks, pull: bool) -> None:
    try:
        plan = prepare_update(store.paths, store.config, docker, app, version, pull)
    except UpdateError as e:
        _note(store, locks, app, update_error=f"Automatisches Update auf {version}: {e}")
        return
    if plan.new_settings:
        labels = ", ".join(f"„{s.label}“" for s in plan.new_settings)
        message = f"Das automatische Update auf {version} braucht neue Einstellungen ({labels}). Bitte von Hand installieren."
        _note(store, locks, app, update_error=message)
        return
    update_app(store, docker, http, plan, now=now, locks=locks)
