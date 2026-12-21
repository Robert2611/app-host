"""Writing status/status.json of every app, which the app reads to warn when
app-host isn't running or its backup failed.

The format belongs to app-host-client (the contract). When it changes,
status.json gets the new format and every older format that apps may still
read is written next to it as status.v<n>.json, so an app that wasn't
updated yet never wrongly shows "app-host nicht erreichbar".
"""

import logging
import socket
from collections.abc import Callable
from datetime import datetime

from app_host_client import StatusFile
from app_host_client.status import FILE_NAME, versioned_file_name

from .backup import MARKER
from .config import AppConfig
from .files import write_json_atomic
from .paths import Paths
from .state import AppState
from .store import Store

log = logging.getLogger(__name__)

# older format version -> conversion of the current status into it. Empty
# while there is only version 1; a new version adds its predecessor here.
OLDER_FORMATS: dict[int, Callable[[StatusFile], dict]] = {}


def default_base_url(port: int = 8090) -> str:
    """http://<address of the VM in the home network>:<port>. The address is
    the one the default route leaves from; connecting a UDP socket sends
    nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # TEST-NET-1, never answered
            address = s.getsockname()[0]
        except OSError:
            address = "127.0.0.1"
    return f"http://{address}:{port}"


def status_of(app: str, app_config: AppConfig, app_state: AppState, nas_mounted: bool,
              base_url: str, now: datetime) -> StatusFile:
    return StatusFile(
        written_at=now,
        app_host_url=f"{base_url.rstrip('/')}/apps/{app}",
        backup_last_success_at=app_state.last_backup_at,
        # only a failed backup; a failed export is shown in app-host itself
        backup_error=app_state.last_error,
        nas_mounted=nas_mounted,
        installed_version=app_config.installed_version,
        latest_version=app_state.latest_version,
    )


def write_status(paths: Paths, app: str, status: StatusFile,
                 older_formats: dict[int, Callable[[StatusFile], dict]] = OLDER_FORMATS) -> None:
    """status.json with the current format and status.v<n>.json for every
    older one. Readable for the app, whatever user its container runs as."""
    folder = paths.app_files(app).status_dir
    for version, convert in older_formats.items():
        write_json_atomic(folder / versioned_file_name(version), convert(status), mode=0o644)
    write_json_atomic(folder / FILE_NAME, status.to_dict(), mode=0o644)


def status_tick(store: Store, base_url: str, now: datetime) -> None:
    """Called every minute. A failure for one app doesn't stop the others."""
    nas_mounted = (store.paths.nas_dir / MARKER).is_file()
    config, state = store.config, store.state
    for app, app_config in config.apps.items():
        status = status_of(app, app_config, state.apps.get(app, AppState()), nas_mounted, base_url, now)
        try:
            write_status(store.paths, app, status)
        except OSError:
            log.exception("could not write the status file of %s", app)
