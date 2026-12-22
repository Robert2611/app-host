"""The scheduler inside the app-host process.

Two loops, so that a long automatic update never holds up the rest:
  * every minute: write the status files, then run the backups that are due,
    then back up config.json (once a day, when it has changed)
  * every minute: look for new versions (each app every 6 hours) and run
    automatic updates

The ticks are blocking (Docker, SQLite, HTTP) and run in worker threads.
An error in a tick is logged and the loop carries on.
"""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .apps import compose_project
from .backup import backup_tick
from .config_backup import ConfigBackup
from .docker import Docker
from .locks import LOCKS, AppLocks
from .registry import Ghcr
from .status import status_tick
from .store import Store
from .updates import update_tick

log = logging.getLogger(__name__)

INTERVAL = 60.0


def local_timezone(path: Path = Path("/etc/localtime")) -> tzinfo:
    """The time zone of the VM with its daylight saving rules; a fixed
    offset would put daily backups an hour off for half the year."""
    try:
        with path.open("rb") as file:
            return ZoneInfo.from_file(file)
    except (OSError, ValueError):
        log.warning("no time zone in %s, using UTC", path)
        return UTC


class Scheduler:
    def __init__(self, store: Store, docker: Docker, http: httpx.Client, registry: Ghcr, base_url: str,
                 local_tz: tzinfo | None = None, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
                 locks: AppLocks = LOCKS, config_backup: ConfigBackup | None = None):
        self.store = store
        self.docker = docker
        self.http = http
        self.registry = registry
        self.base_url = base_url
        self.local_tz = local_tz or local_timezone()
        self.clock = clock
        self.locks = locks
        self.config_backup = config_backup or ConfigBackup(store.paths)

    def minute(self) -> None:
        """Status files first: they tell the apps that app-host is alive,
        however long the backups take."""
        _guarded("status", lambda: status_tick(self.store, self.base_url, self.clock()))
        _guarded("backup", lambda: backup_tick(
            self.store, self.docker, self.clock(), self.local_tz,
            lambda app: compose_project(app, self.store.paths.app_files(app)), self.locks))
        _guarded("config backup", lambda: self.config_backup.tick(self.clock(), self.local_tz))

    def updates(self) -> None:
        _guarded("update", lambda: update_tick(self.store, self.docker, self.http, self.registry,
                                               self.clock, self.locks))

    async def run(self) -> None:
        """Runs until cancelled."""
        await asyncio.gather(_every(INTERVAL, self.minute), _every(INTERVAL, self.updates))


def _guarded(name: str, tick: Callable[[], None]) -> None:
    try:
        tick()
    except Exception:
        log.exception("%s tick failed", name)


async def _every(interval: float, tick: Callable[[], None]) -> None:
    loop = asyncio.get_running_loop()
    while True:
        started = loop.time()
        await asyncio.to_thread(tick)
        await asyncio.sleep(max(0.0, interval - (loop.time() - started)))
