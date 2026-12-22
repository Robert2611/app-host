"""Backing up config.json to the NAS: once a day, when it has changed.

config.json is everything needed to rebuild the VM (apps, versions, ports,
settings without credentials), see docs/restore.md. The copies go to
<NAS>/app-host/<timestamp>_config.json with an entry in backups.log next to
them, under the same rules as the backups of the apps: only with the marker
file on the NAS, under a temporary name and then renamed, never overwritten.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from importlib import metadata

from .backup import MARKER, BackupError, _append_log, list_backups
from .backup_rules import RETRY_AFTER
from .files import write_atomic
from .paths import Paths

log = logging.getLogger(__name__)

FOLDER = "app-host"


def backup_config(paths: Paths, now: datetime) -> str | None:
    """Copy config.json to the NAS unless the newest copy there has the same
    content. Returns the file name, or None when nothing was written.
    Raises BackupError with a German message."""
    try:
        data = paths.config_file.read_bytes()
    except FileNotFoundError:
        return None  # no app added yet
    except OSError as e:
        raise BackupError(f"config.json ließ sich nicht lesen: {e.strerror or e}") from e
    if not (paths.nas_dir / MARKER).is_file():
        raise BackupError("Das NAS ist nicht eingebunden (Markierung fehlt); die Konfiguration wurde nicht gesichert.")
    folder = paths.nas_dir / FOLDER
    checksum = hashlib.sha256(data).hexdigest()
    try:
        folder.mkdir(mode=0o750, exist_ok=True)
        newest = next(iter(list_backups(folder)), None)
        if newest is not None and newest.get("sha256") == checksum:
            return None
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        name, number = f"{stamp}_config.json", 1
        while (folder / name).exists():  # never replace a copy
            number += 1
            name = f"{stamp}_{number}_config.json"
        write_atomic(folder / name, data, mode=0o640)
        _append_log(folder, {
            "file": name,
            "sha256": checksum,
            "size": len(data),
            "created_at": now.isoformat(timespec="seconds"),
            "app_host_version": _version(),
        })
    except OSError as e:
        raise BackupError(f"Die Konfiguration ließ sich nicht aufs NAS schreiben: {e.strerror or e}") from e
    log.info("config.json backed up as %s", name)
    return name


@dataclass
class ConfigBackup:
    """When the scheduler backs up config.json. Kept in memory: after a
    restart the first tick checks again, which writes nothing when the
    content hasn't changed."""

    paths: Paths
    last_day: date | None = None
    retry_at: datetime | None = None
    error: str | None = None
    last_file: str | None = None

    def tick(self, now: datetime, local_tz: tzinfo) -> None:
        day = now.astimezone(local_tz).date()
        if self.retry_at is not None:
            if now < self.retry_at:
                return
        elif self.last_day == day:
            return
        try:
            written = backup_config(self.paths, now)
        except BackupError as e:
            log.error("config backup failed: %s", e)
            self.error = str(e)
            self.retry_at = now + RETRY_AFTER
            return
        self.error, self.retry_at, self.last_day = None, None, day
        if written:
            self.last_file = written


def _version() -> str | None:
    try:
        return metadata.version("app-host")
    except metadata.PackageNotFoundError:
        return None
