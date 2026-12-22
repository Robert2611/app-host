"""Backing up the SQLite database of an app to the NAS, and checking a backup.

  * The copy is made with the online backup API of SQLite while the app keeps
    running, into a temporary file next to the app on the local disk. SQLite
    never opens a file on the NAS: file locking over SMB is unreliable.
  * The copy must pass PRAGMA integrity_check. If its SHA-256 equals the last
    backup, nothing new is written.
  * Only then it goes to the NAS under a temporary name, is synced and renamed.
    Backups are never deleted or overwritten; backups.log lists every backup
    with checksum, app version and image.
  * Without the marker file in the NAS share nothing is written, so backups
    can't silently land on the local disk when the NAS isn't mounted.

Error messages are stored in state.json and shown in the UI and in the apps,
so they are German.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Literal

from app_host_client import DescriptionError, load_description

from .backup_rules import Reason, decide, observe, stamps
from .commands import CommandError
from .config import Config
from .docker import ComposeProject, Docker
from .files import write_atomic
from .locks import LOCKS, AppLocks
from .paths import Paths
from .state import AppState, with_changes
from .store import Store

log = logging.getLogger(__name__)

MARKER = ".nas-marker"
LOG_NAME = "backups.log"
NAME_PATTERN = re.compile(r"^\d{8}T\d{6}Z_v\d+\.\d+\.\d+(_\d+)?\.sqlite3$")


class BackupError(Exception):
    """A known reason why a backup failed. The message is German."""


@dataclass(frozen=True)
class BackupTarget:
    """Everything run_backup() needs to know about one app."""

    app: str
    database: Path  # the live database on the local disk
    work_dir: Path  # local folder for the temporary copy, not inside the data folder
    nas_root: Path  # the NAS share, holds the marker file
    version: str
    image: str
    export_command: tuple[str, ...] | None = None
    project: ComposeProject | None = None

    @property
    def nas_dir(self) -> Path:
        return self.nas_root / self.app


@dataclass(frozen=True)
class BackupOutcome:
    result: Literal["created", "unchanged", "no_database", "failed"]
    file: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.result != "failed"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_backup(target: BackupTarget, state: AppState, reason: Reason, now: datetime,
               docker: Docker) -> tuple[AppState, BackupOutcome]:
    """Back up the database of one app. Never raises: a failure is recorded in
    the returned state and outcome, and the unsaved changes stay unsaved."""
    before = stamps(target.database)  # writes during the backup count as new changes
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    local_copy = target.work_dir / f".backup-{stamp}-{uuid.uuid4().hex[:8]}.sqlite3.tmp"
    try:
        if not (target.nas_root / MARKER).is_file():
            raise BackupError(f"NAS nicht eingebunden: Die Marker-Datei {MARKER} fehlt in {target.nas_root}.")
        if not target.database.is_file():
            return with_changes(state, db_files=before, first_unsaved_change_at=None,
                                last_error=None, last_error_at=None), BackupOutcome("no_database")

        _copy_database(target.database, local_copy)
        _check_integrity(local_copy)
        checksum = sha256_of(local_copy)
        if (checksum == state.last_backup_sha256 and state.last_backup_file
                and (target.nas_dir / state.last_backup_file).is_file()):
            saved = with_changes(state, db_files=before, first_unsaved_change_at=None,
                                 last_error=None, last_error_at=None)
            return saved, BackupOutcome("unchanged", state.last_backup_file)

        export, export_error = _export(target, docker)
        digest = _digest(target, docker)
        target.nas_dir.mkdir(exist_ok=True)
        name = _free_name(target.nas_dir, f"{stamp}_{target.version}")
        _copy_to_nas(local_copy, target.nas_dir / f"{name}.sqlite3")
        export_file = None
        if export is not None:
            export_file = f"{name}.json"
            write_atomic(target.nas_dir / export_file, export, mode=0o640)
        _append_log(target.nas_dir, {
            "file": f"{name}.sqlite3",
            "sha256": checksum,
            "size": local_copy.stat().st_size,
            "created_at": now.isoformat(timespec="seconds"),
            "app": target.app,
            "version": target.version,
            "image": target.image,
            "digest": digest,
            "reason": str(reason),
            "export_file": export_file,
        })
        log.info("backup of %s created: %s", target.app, name)
        saved = with_changes(
            state,
            db_files=before,
            first_unsaved_change_at=None,
            last_backup_at=now,
            last_backup_sha256=checksum,
            last_backup_file=f"{name}.sqlite3",
            last_error=None,
            last_error_at=None,
            # kept apart from last_error: a failing export must not turn every
            # later backup into a retry that ignores the rule of the app
            export_error=export_error,
        )
        return saved, BackupOutcome("created", f"{name}.sqlite3", export_error)
    except (BackupError, sqlite3.Error, OSError) as e:
        message = str(e) if isinstance(e, BackupError) else f"Sicherung fehlgeschlagen: {e}"
        log.error("backup of %s failed: %s", target.app, message)
        return with_changes(state, last_error=message, last_error_at=now), BackupOutcome("failed", error=message)
    finally:
        local_copy.unlink(missing_ok=True)


def _copy_database(database: Path, copy: Path) -> None:
    # mode=rw: never create a database that isn't there
    source = sqlite3.connect(f"file:{database}?mode=rw", uri=True, timeout=30)
    try:
        # closing must not checkpoint: app-host doesn't change the live database
        source.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        source.execute("PRAGMA query_only = 1")
        destination = sqlite3.connect(copy)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()


def _check_integrity(copy: Path) -> None:
    connection = sqlite3.connect(f"file:{copy}?mode=ro&immutable=1", uri=True)
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        connection.close()
    if result != "ok":
        raise BackupError(f"Die Integritätsprüfung der Kopie ist fehlgeschlagen: {result}")


def _export(target: BackupTarget, docker: Docker) -> tuple[bytes | None, str | None]:
    """The JSON export of the app, or the reason why there is none. A failed
    export doesn't stop the backup of the database."""
    if not target.export_command or target.project is None:
        return None, None
    try:
        result = docker.exec(target.project, list(target.export_command))
    except (CommandError, OSError) as e:
        return None, f"Export fehlgeschlagen: {e}"
    if not result.ok:
        return None, f"Export fehlgeschlagen (Exit-Code {result.returncode}): {result.output.strip()[:500]}"
    try:
        json.loads(result.stdout)
    except ValueError:
        return None, "Export fehlgeschlagen: Die Ausgabe ist kein gültiges JSON."
    return result.stdout, None


def _digest(target: BackupTarget, docker: Docker) -> str | None:
    try:
        return docker.image_digest(f"{target.image}:{target.version}")
    except (CommandError, OSError):
        return None


def _free_name(folder: Path, base: str) -> str:
    """A name no backup has yet: backups are never overwritten."""
    name, number = base, 1
    while any((folder / f"{name}{ext}").exists() for ext in (".sqlite3", ".json")):
        number += 1
        name = f"{base}_{number}"
    return name


def _copy_to_nas(source: Path, target: Path) -> None:
    temp = target.with_name(f".{target.name}.tmp")
    try:
        shutil.copyfile(source, temp)
        fd = os.open(temp, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        temp.chmod(0o640)
        if target.exists():  # checked by _free_name; never replace a backup
            raise BackupError(f"Die Sicherung {target.name} gibt es schon.")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _append_log(folder: Path, entry: dict) -> None:
    """backups.log is rewritten as a whole via a temporary file, so it is
    never left with half a line."""
    path = folder / LOG_NAME
    old = path.read_bytes() if path.exists() else b""
    if old and not old.endswith(b"\n"):
        old += b"\n"
    write_atomic(path, old + json.dumps(entry, ensure_ascii=False).encode() + b"\n", mode=0o640)


def list_backups(nas_dir: Path) -> list[dict]:
    """The entries of backups.log, newest first. Broken lines are skipped."""
    try:
        lines = (nas_dir / LOG_NAME).read_text("utf-8").splitlines()
    except FileNotFoundError:
        return []
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and "file" in entry:
            entries.append(entry)
    return list(reversed(entries))


@dataclass(frozen=True)
class VerifyResult:
    name: str
    ok: bool
    problems: tuple[str, ...]
    sha256: str | None
    sha256_logged: str | None
    size: int


def verify_backup(nas_dir: Path, name: str, work_dir: Path) -> VerifyResult:
    """Check one backup without changing it or the live database: checksum
    against backups.log and integrity_check on a local copy."""
    if not NAME_PATTERN.fullmatch(name or ""):  # also rejects paths like ../x
        raise FileNotFoundError(name)
    path = nas_dir / name
    if not path.is_file():
        raise FileNotFoundError(name)
    logged = next((e.get("sha256") for e in list_backups(nas_dir) if e["file"] == name), None)
    problems = []
    staging = work_dir / f".verify-{uuid.uuid4().hex}.sqlite3.tmp"
    try:
        shutil.copyfile(path, staging)
        checksum = sha256_of(staging)
        if logged is None:
            problems.append("Die Sicherung fehlt in backups.log.")
        elif logged != checksum:
            problems.append("Die Prüfsumme passt nicht zu backups.log.")
        try:
            _check_integrity(staging)
        except BackupError as e:
            problems.append(str(e))
        except sqlite3.DatabaseError as e:
            problems.append(f"Die Datei ist keine lesbare SQLite-Datenbank: {e}")
    finally:
        staging.unlink(missing_ok=True)
    return VerifyResult(name, not problems, tuple(problems), checksum, logged, path.stat().st_size)


def target_for(paths: Paths, config: Config, app: str, docker_project: ComposeProject | None = None) -> BackupTarget:
    """The backup target of an app from its configuration and its description."""
    app_config = config.apps[app]
    files = paths.app_files(app)
    description = load_description(files.description_file)
    return BackupTarget(
        app=app,
        database=files.data_dir / description.database,
        work_dir=files.root,
        nas_root=paths.nas_dir,
        version=app_config.installed_version,
        image=app_config.image,
        export_command=description.export_command,
        project=docker_project,
    )


def backup_tick(store: Store, docker: Docker, now: datetime, local_tz: tzinfo,
                project_of: Callable[[str], ComposeProject], locks: AppLocks = LOCKS) -> None:
    """Called every minute: notice changes and run the backups that are due.
    state.json is saved after every app, so a crash loses at most one step.
    An app that is being updated is skipped until the next tick."""
    for app in store.config.apps:
        with locks.try_hold(app) as held:
            if held:
                # read under the lock: an update that just ended may have changed both
                store.put_app_state(app, _backup_tick_app(store, docker, now, local_tz, project_of, app))


def _backup_tick_app(store: Store, docker: Docker, now: datetime, local_tz: tzinfo,
                     project_of: Callable[[str], ComposeProject], app: str) -> AppState:
    config = store.config
    app_state = store.app_state(app)
    try:
        description = load_description(store.paths.app_files(app).description_file)
        target = target_for(store.paths, config, app, project_of(app))
    except (DescriptionError, OSError) as e:
        return with_changes(app_state, last_error=f"Die Beschreibungsdatei ist nicht lesbar: {e}", last_error_at=now)
    app_state = observe(app_state, stamps(target.database), now)
    decision = decide(config.apps[app].backup_rule(description), app_state, now, local_tz)
    if decision.reason is not None:
        app_state, _ = run_backup(target, app_state, decision.reason, now, docker)
    if decision.mark_daily_run:
        app_state = with_changes(app_state, last_scheduled_run_at=now)
    return app_state


def backup_now(store: Store, app: str, docker: Docker, now: Callable[[], datetime],
               project_of: Callable[[str], ComposeProject], locks: AppLocks = LOCKS) -> BackupOutcome:
    """Back up one app right away (button in the UI), whatever its rule says.
    Waits for another action of the app to end."""
    with locks.hold(app):
        app_state = store.app_state(app)
        try:
            target = target_for(store.paths, store.config, app, project_of(app))
        except (DescriptionError, OSError) as e:
            message = f"Die Beschreibungsdatei ist nicht lesbar: {e}"
            store.put_app_state(app, with_changes(app_state, last_error=message, last_error_at=now()))
            return BackupOutcome("failed", error=message)
        app_state, outcome = run_backup(target, app_state, Reason.MANUAL, now(), docker)
        store.put_app_state(app, app_state)
        return outcome
