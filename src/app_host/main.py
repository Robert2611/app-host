"""Starting app-host: the web UI and the scheduler in one process.

  app-host                start the service (systemd runs this)

The port comes from APP_HOST_PORT (default 8090); install.sh sets it in the
systemd unit. --check-start for the self-update follows in step 10.
"""

import argparse
import asyncio
import contextlib
import logging
import os
import sys

import httpx
import uvicorn

from .config import ConfigError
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
    services = Services(store=store, docker=docker, http=http, registry=registry,
                        user=secrets.user, password_hash=secrets.password_hash)
    scheduler = Scheduler(store, docker, http, registry, default_base_url(port))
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
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app-host")
    parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("APP_HOST_PORT", DEFAULT_PORT))
    try:
        app = build(Paths(), port)
    except (ConfigError, SecretsError) as e:
        sys.exit(f"app-host cannot start: {e}")
    # the UI is only reachable in the home network (no reverse proxy)
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
