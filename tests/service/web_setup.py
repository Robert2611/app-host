"""A complete UI with fakes, for the API tests and the browser tests:
brau-app v1.0.0 added, with a database and a mounted NAS. ghcr.io offers
v0.9.0, v1.0.0, v1.1.0 and v2.0.0; v2.0.0 needs a new setting."""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from app_host.apps import add_app, inspect_image
from app_host.auth import hash_password
from app_host.backup import MARKER
from app_host.jobs import Jobs
from app_host.locks import AppLocks
from app_host.paths import Paths
from app_host.registry import Ghcr
from app_host.store import Store
from app_host.web import Services

from .fakes import FakeDocker
from .self_update_fakes import FakePip, github, keep, updater

USER = "admin"
PASSWORD = "richtig-geheim"
PASSWORD_HASH = hash_password(PASSWORD, n=2**10)  # fast for tests
IMAGE = "ghcr.io/robert2611/brau-app"
OTHER_IMAGE = "ghcr.io/robert2611/finanzprognose"
COMPOSE = b"services:\n  app:\n    image: ${APP_IMAGE}\n"


def description(name="brau-app", title="Brau-App", image=IMAGE, port=8081, extra=b"") -> bytes:
    return f"""\
format_version: 1
name: {name}
title: {title}
image: {image}
default_port: {port}
database: brau.sqlite3
health_check:
  path: /health
  timeout: 1s
settings:
  - name: BASIC_AUTH_USER
    label: Benutzername
  - name: BASIC_AUTH_PASSWORD
    label: Passwort
    secret: true
""".encode() + extra


NEW_SETTING = b"""\
  - name: BREWERY_NAME
    label: Name der Brauerei
"""


def image_files(desc: bytes) -> dict[str, bytes]:
    return {"/app-host/app.yaml": desc, "/app-host/compose.yml": COMPOSE}


@dataclass
class Setup:
    services: Services
    docker: FakeDocker
    paths: Paths
    pip: FakePip  # app-host 1.0.0 is installed, GitHub offers 1.1.0
    restarts: list[str]


def tags_answer(tags: dict[str, list[str]]):
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"token": "t"})
        repository = request.url.path.removeprefix("/v2/").removesuffix("/tags/list")
        if f"ghcr.io/{repository}" not in tags:
            return httpx.Response(404)
        return httpx.Response(200, json={"tags": tags[f"ghcr.io/{repository}"]})
    return answer


def make_setup(paths: Paths, health_status: int = 200) -> Setup:
    docker = FakeDocker(images={
        f"{IMAGE}:v0.9.0": image_files(description()),
        f"{IMAGE}:v1.0.0": image_files(description()),
        f"{IMAGE}:v1.1.0": image_files(description(title="Brau-App")),
        f"{IMAGE}:v2.0.0": image_files(description(extra=NEW_SETTING)),
        f"{OTHER_IMAGE}:v3.0.0": image_files(description("finanzprognose", "Finanzprognose", OTHER_IMAGE, 8082)),
    })
    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(health_status)))
    registry = Ghcr(httpx.Client(transport=httpx.MockTransport(tags_answer({
        IMAGE: ["v0.9.0", "v1.0.0", "v1.1.0", "v2.0.0", "latest"],
        OTHER_IMAGE: ["v3.0.0"],
    }))))
    store = Store(paths)
    paths.nas_dir.mkdir(exist_ok=True)
    (paths.nas_dir / MARKER).write_text("")
    info = inspect_image(docker, IMAGE, "v1.0.0")
    add_app(store, docker, http, info, 8081, {"BASIC_AUTH_USER": "robert", "BASIC_AUTH_PASSWORD": "x"},
            user="999:999", port_free=lambda port: True)
    db = sqlite3.connect(paths.app_files("brau-app").data_dir / "brau.sqlite3")
    db.execute("CREATE TABLE t (x)")
    db.execute("INSERT INTO t VALUES (1)")
    db.commit()
    db.close()
    pip = FakePip("1.0.0")
    keep(paths, "1.0.0")
    restarts = []
    services = Services(store=store, docker=docker, http=http, registry=registry, user=USER,
                        password_hash=PASSWORD_HASH, jobs=Jobs(), locks=AppLocks(),
                        clock=lambda: datetime.now(UTC),
                        self_updater=updater(paths, pip, github(["1.1.0", "1.0.0"])),
                        restart=lambda: restarts.append(pip.installed))
    return Setup(services, docker, paths, pip, restarts)
