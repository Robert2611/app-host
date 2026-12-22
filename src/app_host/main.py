"""Starting app-host: the web UI and the scheduler in one process.

  app-host                start the service (systemd runs this)
  app-host --check-start  load everything the service needs without opening
                          the port; the self-update runs it on a new version

The port comes from APP_HOST_PORT (default 8090); install.sh sets it in the
systemd unit.
"""

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from importlib import metadata

import httpx
import uvicorn
from app_host_client import DescriptionError, load_description

from .config import ConfigError
from .config_backup import ConfigBackup
from .credentials import SecretsError, load_secrets
from .docker import DockerCli
from .paths import Paths
from .registry import Ghcr
from .scheduler import Scheduler
from .status import default_base_url
from .store import Store
from .web import Services, create_app

log = logging.getLogger("app_host")

DEFAULT_PORT = 8090


def build(paths: Paths, port: int):
    """The web app with the scheduler running alongside it."""
    secrets = load_secrets(paths)
    store = Store.load(paths)
    http = httpx.Client()
    registry = Ghcr(http, secrets.ghcr_user, secrets.ghcr_token)
    docker = DockerCli()
    config_backup = ConfigBackup(paths)
    services = Services(store=store, docker=docker, http=http, registry=registry,
                        user=secrets.user, password_hash=secrets.password_hash, config_backup=config_backup)
    scheduler = Scheduler(store, docker, http, registry, default_base_url(port), config_backup=config_backup)
    app = create_app(services)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(scheduler.run())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            http.close()

    app.router.lifespan_context = lifespan
    app.state.store = store
    app.state.http = http
    return app


def check_start(paths: Paths, port: int) -> list[str]:
    """What would stop this version from running: an app-host-client of
    another version (the dependency isn't pinned), unreadable secrets or
    config, an app.yaml the schemas of this version reject. Builds the app
    like the service, but opens no port and starts no scheduler. Store.load
    sets a broken state.json aside, as the service's start would."""
    problems = []
    versions = {}
    for package in ("app-host", "app-host-client"):
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            problems.append(f"{package} is not installed")
    if len(versions) == 2 and versions["app-host"] != versions["app-host-client"]:
        problems.append(f"app-host {versions['app-host']} needs app-host-client of the same version, "
                        f"found {versions['app-host-client']}")
    try:
        app = build(paths, port)
    except (ConfigError, SecretsError, OSError) as e:
        return [*problems, str(e)]
    app.state.http.close()
    store = app.state.store
    for name in sorted(store.config.apps):
        try:
            load_description(paths.app_files(name).description_file)
        except (DescriptionError, OSError) as e:
            problems.append(f"{name}: {e}")
    return problems


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app-host")
    parser.add_argument("--check-start", action="store_true",
                        help="check that this version can start, without opening the port")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("APP_HOST_PORT", DEFAULT_PORT))
    if args.check_start:
        problems = check_start(Paths(), port)
        for problem in problems:
            print(f"check-start: {problem}", file=sys.stderr)
        sys.exit(1 if problems else 0)
    try:
        app = build(Paths(), port)
    except (ConfigError, SecretsError) as e:
        sys.exit(f"app-host cannot start: {e}")
    # the UI is only reachable in the home network (no reverse proxy)
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
