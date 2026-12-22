"""The web UI of app-host: a JSON API under /api and the static frontend.

Every request needs Basic Auth; changing requests also need an Origin
header that names app-host itself (auth.py). Long actions run as jobs
(jobs.py). Messages for the user are German.
"""

import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import httpx
from app_host_client import (
    BackupRule,
    DescriptionError,
    load_description,
    parse_backup_rule,
)
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from .apps import AddAppError, add_app, compose_project, inspect_image
from .auth import check_login, origin_allowed
from .backup import MARKER, backup_now, list_backups, verify_backup
from .commands import CommandError
from .config import AppConfig
from .config_backup import ConfigBackup
from .docker import Docker
from .jobs import JobFailed, Jobs
from .locks import LOCKS, AppLocks
from .registry import Ghcr, RegistryError, version_key
from .self_update import SelfUpdateError, SelfUpdater, is_newer
from .store import Store
from .updates import (
    UpdateError,
    available_versions,
    is_downgrade,
    prepare_update,
    update_app,
)

log = logging.getLogger(__name__)

STATIC = resources.files(__package__) / "static"
SECURITY_HEADERS = {
    # all scripts and styles are files of app-host: no inline code, no other origins
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


@dataclass
class Services:
    """Everything the UI works with; tests pass fakes."""

    store: Store
    docker: Docker
    http: httpx.Client
    registry: Ghcr
    user: str
    password_hash: str = field(repr=False)
    jobs: Jobs = field(default_factory=Jobs)
    locks: AppLocks = LOCKS
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    pull: bool = True  # False in tests: images are there already
    config_backup: ConfigBackup | None = None  # shared with the scheduler
    self_updater: SelfUpdater | None = None  # None: from store.paths and http
    # after a self-update; systemd (Restart=always) starts the new version
    restart: Callable[[], None] | None = None


RESTART_DELAY = 2.0  # seconds, so the UI can still read the job's result


def _exit_now() -> None:
    logging.shutdown()
    os._exit(0)


def restart_when_idle(store: Store, locks: AppLocks, delay: float = RESTART_DELAY,
                      exit: Callable[[], None] = _exit_now) -> threading.Thread:
    """Exit the process once no app is busy. Takes every app's lock and never
    gives it back, so nothing starts in between; files are written atomically,
    so exiting without the usual shutdown loses nothing."""
    def run() -> None:
        time.sleep(delay)
        taken: set[str] = set()
        while missing := set(store.config.apps) - taken:  # an app may be added meanwhile
            for app in sorted(missing):
                locks.take_for_good(app)
                taken.add(app)
        log.info("restarting for the new version")
        exit()

    thread = threading.Thread(target=run, name="restart", daemon=True)
    thread.start()
    return thread


# --- request bodies

class BackupRuleBody(BaseModel):
    schedule: str
    quiet: str | None = None
    max_delay: str | None = None
    time: str | None = None


class AppSettingsBody(BaseModel):
    auto_update: bool
    backup_override: BackupRuleBody | None = None


class UpdateBody(BaseModel):
    version: str
    values: dict[str, str] = Field(default_factory=dict)


class SelfUpdateBody(BaseModel):
    previous: bool = False  # go back to the kept version before


class InspectBody(BaseModel):
    image: str
    version: str


class AddBody(InspectBody):
    port: int
    values: dict[str, str] = Field(default_factory=dict)
    auto_update: bool = False


# --- helpers

def format_duration(value: timedelta) -> str:
    seconds = int(value.total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds and seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def rule_to_dict(rule: BackupRule) -> dict:
    """The rule in the form of app.yaml."""
    data: dict = {"schedule": rule.schedule}
    if rule.schedule == "on_change":
        data["quiet"] = format_duration(rule.quiet)
        data["max_delay"] = format_duration(rule.max_delay)
    if rule.schedule == "daily":
        data["time"] = rule.time
    return data


def _time(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z") if value else None


def _not_found(app: str) -> HTTPException:
    return HTTPException(404, f"Die App „{app}“ ist nicht aufgenommen.")


class Security(BaseHTTPMiddleware):
    """Basic Auth for everything, the Origin check for changing requests."""

    def __init__(self, app, services: Services):
        super().__init__(app)
        self.services = services
        # scrypt is slow on purpose; remember a few headers that passed
        self._passed: set[bytes] = set()

    async def dispatch(self, request: Request, call_next):
        header = request.headers.get("authorization", "")
        key = hashlib.sha256(header.encode("utf-8")).digest()
        if key not in self._passed:
            if not check_login(request.headers, self.services.user, self.services.password_hash):
                return PlainTextResponse("Anmeldung erforderlich", 401,
                                         headers={"WWW-Authenticate": 'Basic realm="app-host", charset="UTF-8"'})
            if len(self._passed) > 16:
                self._passed.clear()
            self._passed.add(key)
        if not origin_allowed(request.method, request.headers, request.url.scheme):
            return PlainTextResponse("Anfrage von einer fremden Seite abgelehnt", 403)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response


def create_app(services: Services) -> FastAPI:
    s = services
    updater = s.self_updater or SelfUpdater(s.store.paths, s.http)
    restart = s.restart or (lambda: restart_when_idle(s.store, s.locks))
    self_update_start = threading.Lock()  # two clicks at once start one update
    app = FastAPI(title="app-host", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Security, services=s)

    # also Starlette's own 404/405, so every error has the same JSON form
    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if not isinstance(exc, HTTPException):  # Starlette's own, with an English text
            detail = {404: "Nicht gefunden.", 405: "Diese Anfrage ist hier nicht erlaubt."}.get(exc.status_code, detail)
        return JSONResponse({"error": detail}, exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(part) for part in first.get("loc", ())[1:])
        return JSONResponse({"error": f"Ungültige Anfrage: {where} {first.get('msg', '')}".strip()}, 400)

    def project_of(name: str):
        return compose_project(name, s.store.paths.app_files(name))

    def app_config(name: str) -> AppConfig:
        config = s.store.config
        if name not in config.apps:
            raise _not_found(name)
        return config.apps[name]

    def nas_mounted() -> bool:
        return (s.store.paths.nas_dir / MARKER).is_file()

    def summary(name: str, config: AppConfig, nas: bool) -> dict:
        state = s.store.app_state(name)
        problems = []
        title = name
        rule = None
        try:
            description = load_description(s.store.paths.app_files(name).description_file)
            title = description.title
            rule = rule_to_dict(config.backup_rule(description))
        except DescriptionError as e:
            problems.append({"kind": "description", "message": f"Die Beschreibungsdatei ist nicht lesbar: {e}"})
        if not nas:
            problems.append({"kind": "nas", "message": "Das NAS ist nicht eingebunden. Es werden keine Sicherungen angelegt."})
        if state.last_error:
            problems.append({"kind": "backup", "message": f"Sicherung fehlgeschlagen: {state.last_error}"})
        if state.export_error:
            problems.append({"kind": "export", "message": state.export_error})
        if state.update_error:
            problems.append({"kind": "update", "message": state.update_error})
        try:
            running = s.docker.is_running(project_of(name))
        except CommandError:
            running = None
        latest = state.latest_version
        return {
            "name": name,
            "title": title,
            "running": running,
            "port": config.port,
            "installed_version": config.installed_version,
            "latest_version": latest,
            "update_available": latest is not None and version_key(latest) > version_key(config.installed_version),
            "auto_update": config.auto_update,
            "backup_rule": rule,
            "backup_rule_source": "app" if config.backup_override is None else "custom",
            "last_backup_at": _time(state.last_backup_at),
            "versions_checked_at": _time(state.versions_checked_at),
            "problems": problems,
            "job": s.jobs.running_for(name),
        }

    # --- reading

    @app.get("/api/status")
    def status() -> dict:
        return {"version": updater.installed(), "nas_mounted": nas_mounted(),
                "config_backup_error": s.config_backup.error if s.config_backup else None}

    @app.get("/api/apps")
    def apps() -> list[dict]:
        nas = nas_mounted()
        return [summary(name, config, nas) for name, config in sorted(s.store.config.apps.items())]

    @app.get("/api/apps/{name}")
    def app_details(name: str) -> dict:
        config = app_config(name)
        details = summary(name, config, nas_mounted())
        details["backups"] = list_backups(s.store.paths.nas_app_dir(name))  # newest first
        details["settings"] = config.settings
        details["backup_override"] = config.backup_override
        try:
            description = load_description(s.store.paths.app_files(name).description_file)
            details["backup_rule_of_app"] = rule_to_dict(description.backup)
        except DescriptionError:
            details["backup_rule_of_app"] = None
        return details

    @app.get("/api/apps/{name}/update-log", response_class=PlainTextResponse)
    def update_log(name: str) -> str:
        app_config(name)
        try:
            return s.store.paths.app_files(name).update_log.read_text("utf-8", errors="replace")
        except FileNotFoundError:
            return ""

    @app.get("/api/apps/{name}/versions")
    def versions(name: str) -> dict:
        config = app_config(name)
        try:
            found = available_versions(s.registry, config)
        except UpdateError as e:
            raise HTTPException(502, str(e)) from None
        installed = config.installed_version
        return {
            "installed_version": installed,
            "versions": [{"version": v, "installed": v == installed, "older": is_downgrade(installed, v)}
                         for v in found],
        }

    @app.get("/api/registry/versions")
    def registry_versions(image: str) -> list[str]:
        try:
            return s.registry.versions(image)
        except RegistryError as e:
            raise HTTPException(502, f"Die Versionen ließen sich nicht abrufen: {e}") from None

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        found = s.jobs.get(job_id)
        if found is None:
            raise HTTPException(404, "Diese Aktion ist nicht bekannt (app-host wurde vielleicht neu gestartet).")
        return found

    @app.get("/api/self")
    def self_state() -> dict:
        previous = updater.previous()
        return {"version": updater.installed(), "editable": updater.editable(),
                "previous_version": previous.version if previous else None}

    @app.get("/api/self/latest")
    def self_latest() -> dict:
        try:
            release = updater.latest()
        except SelfUpdateError as e:
            raise HTTPException(502, str(e)) from None
        version = release.version.removeprefix("v")
        return {"version": version, "newer": is_newer(version, updater.installed())}

    @app.post("/api/self/update", status_code=202)
    def start_self_update(body: SelfUpdateBody) -> dict:
        def work(progress):
            try:
                version = updater.go_back(progress) if body.previous else updater.update(progress)
            except SelfUpdateError as e:
                raise JobFailed(str(e)) from None
            progress("app-host startet neu, sobald keine App mehr beschäftigt ist")
            restart()
            return {"version": version, "restarting": True}

        with self_update_start:
            if any(job["kind"] == "self-update" for job in s.jobs.running()):
                raise HTTPException(409, "Ein Update von app-host läuft schon.")
            return s.jobs.start("self-update", None, work).to_dict()

    # --- changing

    @app.put("/api/apps/{name}/settings")
    def change_settings(name: str, body: AppSettingsBody) -> dict:
        override = body.backup_override.model_dump(exclude_none=True) if body.backup_override else None
        if override is not None:
            try:
                parse_backup_rule(override)
            except DescriptionError as e:
                raise HTTPException(400, f"Die Sicherungsregel ist ungültig: {e}") from None
        with s.locks.try_hold(name) as held:
            if not held:
                raise HTTPException(409, "Für diese App läuft gerade eine Aktion. Bitte danach erneut versuchen.")
            current = app_config(name)
            try:
                changed = AppConfig.model_validate(
                    {**current.model_dump(), "auto_update": body.auto_update, "backup_override": override})
            except ValidationError as e:
                raise HTTPException(400, f"Ungültige Einstellung: {e.errors()[0]['msg']}") from None
            s.store.put_app_config(name, changed)
        return summary(name, changed, nas_mounted())

    @app.post("/api/apps/{name}/backup", status_code=202)
    def start_backup(name: str) -> dict:
        app_config(name)

        def work(progress):
            progress("Sicherung läuft")
            outcome = backup_now(s.store, name, s.docker, s.clock, project_of, s.locks)
            if not outcome.ok:
                raise JobFailed(outcome.error)
            messages = {"created": "Sicherung angelegt", "unchanged": "Keine Änderung seit der letzten Sicherung",
                        "no_database": "Die App hat noch keine Datenbank"}
            return {"outcome": outcome.result, "file": outcome.file, "message": messages[outcome.result],
                    "export_error": outcome.error}

        return s.jobs.start("backup", name, work).to_dict()

    @app.post("/api/apps/{name}/backups/{file}/verify")
    def verify(name: str, file: str) -> dict:
        app_config(name)
        try:
            result = verify_backup(s.store.paths.nas_app_dir(name), file, s.store.paths.app_dir(name))
        except FileNotFoundError:
            raise HTTPException(404, "Die Sicherung wurde nicht gefunden.") from None
        except OSError as e:
            raise HTTPException(503, f"Die Sicherung ließ sich nicht lesen: {e.strerror or e}") from None
        return {"name": result.name, "ok": result.ok, "problems": list(result.problems),
                "sha256": result.sha256, "sha256_logged": result.sha256_logged, "size": result.size}

    @app.post("/api/apps/{name}/update", status_code=202)
    def start_update(name: str, body: UpdateBody) -> dict:
        app_config(name)

        def work(progress):
            progress(f"Image {body.version} wird geladen")
            try:
                plan = prepare_update(s.store.paths, s.store.config, s.docker, name, body.version, s.pull)
            except UpdateError as e:
                raise JobFailed(str(e), output=e.output) from None
            missing = [st for st in plan.new_settings if st.name not in body.values]
            if missing:
                raise JobFailed("Die neue Version braucht weitere Einstellungen.", result={"needs_settings": [
                    {"name": st.name, "label": st.label, "secret": st.secret} for st in plan.new_settings]})
            try:
                result = update_app(s.store, s.docker, s.http, plan, body.values, now=s.clock, locks=s.locks,
                                    progress=progress)
            except UpdateError as e:
                raise JobFailed(str(e), output=e.output) from None
            if result.error:
                raise JobFailed(result.error, output=result.log)
            return {"message": f"Version {body.version} läuft.", "log": result.log}

        return s.jobs.start("update", name, work).to_dict()

    @app.post("/api/inspect", status_code=202)
    def start_inspect(body: InspectBody) -> dict:
        def work(progress):
            progress(f"Image {body.image}:{body.version} wird geladen")
            try:
                info = inspect_image(s.docker, body.image, body.version, s.pull)
            except AddAppError as e:
                raise JobFailed(str(e), output=e.output) from None
            d = info.description
            return {
                "name": d.name, "title": d.title, "image": d.image, "version": info.version,
                "default_port": d.default_port,
                "settings": [{"name": st.name, "label": st.label, "secret": st.secret} for st in d.settings],
                "already_added": d.name in s.store.config.apps,
            }

        return s.jobs.start("inspect", None, work).to_dict()

    @app.post("/api/apps", status_code=202)
    def start_add(body: AddBody) -> dict:
        def work(progress):
            progress(f"Image {body.image}:{body.version} wird geladen")
            try:
                info = inspect_image(s.docker, body.image, body.version, s.pull)
                result = add_app(s.store, s.docker, s.http, info, body.port, body.values, body.auto_update,
                                 now=s.clock, progress=progress)
            except AddAppError as e:
                raise JobFailed(str(e), output=e.output) from None
            return {"name": info.description.name, "healthy": result.healthy, "log": result.log}

        return s.jobs.start("add", None, work).to_dict()

    # --- frontend: the same page for every path, the script shows the view

    def index() -> Response:
        return FileResponse(Path(str(STATIC / "index.html")), media_type="text/html; charset=utf-8")

    app.get("/", include_in_schema=False)(index)
    app.get("/add", include_in_schema=False)(index)
    app.get("/apps/{name}", include_in_schema=False)(lambda name: index())
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    return app
