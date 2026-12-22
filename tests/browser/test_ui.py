"""The UI in Chromium against a real server with fakes (service/web_setup.py)."""

import dataclasses
import socket
import threading
import time

import pytest
import uvicorn
from service.web_setup import (
    OTHER_IMAGE,
    PASSWORD,
    USER,
    description,
    image_files,
    make_setup,
)

from app_host.backup import MARKER
from app_host.config import load_config
from app_host.config_backup import ConfigBackup
from app_host.paths import Paths
from app_host.state import AppState
from app_host.web import create_app


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def paths(tmp_path) -> Paths:
    folders = {field.name: tmp_path / field.name for field in dataclasses.fields(Paths)}
    for name in ("state_dir", "etc_dir"):
        folders[name].mkdir()
    return Paths(**folders)


@pytest.fixture
def setup(paths):
    return make_setup(paths)


@pytest.fixture
def server(setup):
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(setup.services), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.01)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def ui(browser, server):
    context = browser.new_context(http_credentials={"username": USER, "password": PASSWORD},
                                  locale="de-DE", timezone_id="Europe/Berlin")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(error))
    page.base = server
    yield page
    context.close()
    assert errors == []


def open_(page, path="/"):
    page.goto(page.base + path)


def job_finished(page, status="done"):
    page.locator(f".job[data-job-status='{status}']").wait_for(timeout=10000)


def test_login_is_required(browser, server):
    context = browser.new_context()
    response = context.request.get(server + "/")
    assert response.status == 401
    assert response.headers["www-authenticate"].startswith("Basic")
    context.close()


def test_overview_shows_the_apps_and_their_errors(ui, setup):
    setup.services.store.put_app_state("brau-app", AppState(latest_version="v1.1.0", update_error="ghcr.io answered 500"))
    (setup.paths.nas_dir / MARKER).unlink()
    open_(ui)
    row = ui.locator("tr[data-app='brau-app']")
    row.wait_for()
    assert "Brau-App" in row.inner_text()
    assert "läuft" in row.inner_text()
    assert "v1.1.0 verfügbar" in row.inner_text()
    assert "Standard der App" in row.inner_text()
    assert "ghcr.io answered 500" in row.inner_text()
    assert "Das NAS ist nicht eingebunden" in ui.locator("#global-warning").inner_text()


def test_the_link_of_the_status_file_opens_the_app(ui):
    open_(ui, "/apps/brau-app")
    ui.get_by_role("heading", name="Brau-App", exact=True).wait_for()
    assert ui.title() == "Brau-App – app-host"
    assert "Aufnahme von brau-app v1.0.0" in ui.locator("#update-log").inner_text()


def test_navigation_between_views(ui):
    open_(ui)
    ui.get_by_role("link", name="Brau-App").click()
    ui.get_by_role("heading", name="Brau-App", exact=True).wait_for()
    assert ui.url.endswith("/apps/brau-app")
    ui.go_back()
    ui.get_by_role("heading", name="Apps", exact=True).wait_for()


def test_install_the_newest_version(ui, setup):
    open_(ui, "/apps/brau-app")
    select = ui.locator("#version-select")
    ui.locator("#version-select option[value='v1.1.0']").wait_for(state="attached")
    select.select_option("v1.1.0")
    ui.get_by_role("button", name="Installieren").click()
    job_finished(ui)
    steps = ui.locator(".job li").all_inner_texts()
    assert steps[0] == "Image v1.1.0 wird geladen"
    assert "Sicherung vor dem Update" in steps
    assert "Version v1.1.0 läuft." in ui.locator(".job").inner_text()
    assert load_config(setup.paths).apps["brau-app"].installed_version == "v1.1.0"
    ui.locator("#update-log", has_text="Update von brau-app v1.0.0 auf v1.1.0").wait_for()
    ui.locator("tr[data-file]").first.wait_for()  # the backup before the update is listed
    assert "vor Update" in ui.locator("tr[data-file]").first.inner_text()


def test_an_older_version_asks_first(ui, setup):
    open_(ui, "/apps/brau-app")
    ui.locator("#version-select option[value='v0.9.0']").wait_for(state="attached")
    ui.locator("#version-select").select_option("v0.9.0")
    messages = []

    def dismiss(dialog):
        messages.append(dialog.message)
        dialog.dismiss()
    ui.once("dialog", dismiss)
    ui.get_by_role("button", name="Installieren").click()
    ui.wait_for_timeout(300)
    assert "älter als die installierte Version v1.0.0" in messages[0]
    assert load_config(setup.paths).apps["brau-app"].installed_version == "v1.0.0"

    ui.once("dialog", lambda dialog: dialog.accept())
    ui.get_by_role("button", name="Installieren").click()
    job_finished(ui)
    assert load_config(setup.paths).apps["brau-app"].installed_version == "v0.9.0"


def test_a_version_with_new_settings(ui, setup):
    open_(ui, "/apps/brau-app")
    ui.locator("#version-select option[value='v2.0.0']").wait_for(state="attached")
    ui.get_by_role("button", name="Installieren").click()  # the newest is preselected
    job_finished(ui, "failed")
    ui.get_by_label("Name der Brauerei").fill("Hausbrauerei")
    ui.get_by_role("button", name="Mit diesen Einstellungen installieren").click()
    job_finished(ui)
    config = load_config(setup.paths).apps["brau-app"]
    assert (config.installed_version, config.settings["BREWERY_NAME"]) == ("v2.0.0", "Hausbrauerei")


def test_automatic_updates_on_and_off(ui, setup):
    open_(ui, "/apps/brau-app")
    checkbox = ui.get_by_label("Neue Versionen automatisch einspielen")
    checkbox.check()
    for _ in range(50):
        if load_config(setup.paths).apps["brau-app"].auto_update:
            break
        time.sleep(0.05)
    assert load_config(setup.paths).apps["brau-app"].auto_update is True
    ui.reload()
    assert ui.get_by_label("Neue Versionen automatisch einspielen").is_checked()


def test_custom_backup_rule_and_back(ui, setup):
    open_(ui, "/apps/brau-app")
    assert "Standard der App" in ui.locator("#rule-current").inner_text()
    ui.get_by_label("Eigene Regel").check()
    ui.get_by_label("Art").select_option("daily")
    ui.get_by_label("Uhrzeit").fill("02:30")
    ui.get_by_role("button", name="Regel speichern").click()
    ui.get_by_text("Gespeichert.").wait_for()
    assert load_config(setup.paths).apps["brau-app"].backup_override == {"schedule": "daily", "time": "02:30"}
    assert "Täglich um 02:30 Uhr" in ui.locator("#rule-current").inner_text()
    assert "eigene Regel" in ui.locator("#rule-current").inner_text()

    ui.get_by_label("Standard der App").check()
    ui.get_by_role("button", name="Regel speichern").click()
    ui.locator("#rule-current", has_text="(Standard der App)").wait_for()
    assert load_config(setup.paths).apps["brau-app"].backup_override is None


def test_an_invalid_rule_is_refused(ui):
    open_(ui, "/apps/brau-app")
    ui.get_by_label("Eigene Regel").check()
    ui.get_by_label("Ruhezeit").fill("eine Stunde")
    ui.get_by_role("button", name="Regel speichern").click()
    assert "Die Sicherungsregel ist ungültig" in ui.get_by_role("alert").first.inner_text()


def test_backup_now_and_verify(ui):
    open_(ui, "/apps/brau-app")
    ui.get_by_text("Noch keine Sicherung.").wait_for()
    ui.get_by_role("button", name="Jetzt sichern").click()
    job_finished(ui)
    assert "Sicherung angelegt" in ui.locator(".job").inner_text()
    row = ui.locator("tr[data-file]").first
    row.wait_for()
    assert "von Hand" in row.inner_text()
    row.get_by_role("button", name="Prüfen").click()
    row.get_by_text("in Ordnung").wait_for()


def test_a_failed_backup_is_shown(ui, setup):
    (setup.paths.nas_dir / MARKER).unlink()
    open_(ui, "/apps/brau-app")
    ui.get_by_role("button", name="Jetzt sichern").click()
    job_finished(ui, "failed")
    assert "NAS nicht eingebunden" in ui.locator(".job").inner_text()
    ui.locator("[data-problem='backup']").wait_for(timeout=20000)


def test_add_an_app(ui, setup):
    open_(ui)
    ui.get_by_role("button", name="App aufnehmen").click()
    ui.get_by_label("Image auf ghcr.io").fill(OTHER_IMAGE)
    ui.get_by_role("button", name="Versionen laden").click()
    ui.locator("#add-version option[value='v3.0.0']").wait_for(state="attached")
    ui.get_by_role("button", name="Weiter").click()
    ui.get_by_label("Port").wait_for()
    assert ui.get_by_label("Port").input_value() == "8082"
    ui.get_by_label("Port").fill(str(free_port()))
    ui.get_by_label("Benutzername").fill("robert")
    assert ui.get_by_label("Passwort").get_attribute("type") == "password"
    ui.get_by_label("Passwort").fill("geheim")
    ui.get_by_role("button", name="Aufnehmen").click()
    ui.get_by_role("heading", name="Finanzprognose", exact=True).wait_for(timeout=10000)
    assert ui.url.endswith("/apps/finanzprognose")
    assert "finanzprognose" in load_config(setup.paths).apps


def test_values_are_shown_as_text(ui, setup):
    evil = '<img src=x onerror="window.injected=1">'
    files = setup.paths.app_files("brau-app")
    files.description_file.write_bytes(description(title=f"'{evil}'"))
    setup.services.store.put_app_state("brau-app", AppState(update_error=evil))
    open_(ui)
    ui.locator("tr[data-app='brau-app']").wait_for()
    assert evil in ui.locator("tr[data-app='brau-app']").inner_text()
    open_(ui, "/apps/brau-app")
    ui.get_by_role("heading", name=evil, exact=True).wait_for()  # the YAML quotes are not part of it
    assert ui.evaluate("window.injected") is None
    assert ui.locator("main img").count() == 0


def test_a_registry_error_is_shown(ui, setup):
    setup.docker.images[f"{OTHER_IMAGE}:v3.0.0"] = image_files(description())
    open_(ui, "/add")
    ui.get_by_label("Image auf ghcr.io").fill("ghcr.io/robert2611/missing")
    ui.get_by_role("button", name="Versionen laden").click()
    assert "Versionen ließen sich nicht abrufen" in ui.get_by_role("alert").first.inner_text()


# --- app-host itself

def test_self_update(ui, setup):
    open_(ui)
    section = ui.locator("#self")
    section.get_by_text("Installiert: Version 1.0.0").wait_for()
    assert ui.locator("#own-version").inner_text() == "Version 1.0.0"
    section.get_by_role("button", name="Nach Update suchen").click()
    section.get_by_text("Version 1.1.0 verfügbar.").wait_for()
    section.get_by_role("button", name="Version 1.1.0 installieren").click()
    # the job ends, the page waits for the new version and reloads
    ui.locator("#own-version", has_text="Version 1.1.0").wait_for(timeout=15000)
    assert setup.restarts == ["1.1.0"]
    section.get_by_role("button", name="Version 1.0.0 wiederherstellen").wait_for()


def test_self_update_when_newest(ui, setup):
    setup.pip.installed = "1.1.0"
    open_(ui)
    ui.locator("#self").get_by_role("button", name="Nach Update suchen").click()
    ui.locator("#self").get_by_text("Version 1.1.0 ist die neueste.").wait_for()


def test_self_update_that_fails(ui, setup):
    setup.pip.broken.add("1.1.0")
    open_(ui)
    section = ui.locator("#self")
    section.get_by_role("button", name="Nach Update suchen").click()
    section.get_by_role("button", name="Version 1.1.0 installieren").click()
    job_finished(ui, "failed")
    assert "Version 1.0.0 wurde wieder installiert." in section.locator(".problem").inner_text()
    assert setup.restarts == []


def test_failed_config_backup_is_shown(ui, setup):
    setup.services.config_backup = ConfigBackup(setup.paths, error="Die Konfiguration ließ sich nicht aufs NAS schreiben: Permission denied")
    open_(ui)
    alert = ui.locator("#global-warning [role=alert]")
    alert.wait_for()
    assert alert.inner_text() == ("Sicherung der Konfiguration fehlgeschlagen: "
                                  "Die Konfiguration ließ sich nicht aufs NAS schreiben: Permission denied")
