"""The JSON API of the UI, with fakes (web_setup.py)."""

import sqlite3
import threading
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app_host.backup import MARKER
from app_host.config import load_config
from app_host.config_backup import ConfigBackup
from app_host.state import AppState
from app_host.web import create_app, format_duration, restart_when_idle

from .self_update_fakes import github, keep
from .web_setup import IMAGE, OTHER_IMAGE, PASSWORD, USER, make_setup

ORIGIN = "http://testserver"


@pytest.fixture
def setup(paths):
    return make_setup(paths)


@pytest.fixture
def client(setup):
    client = TestClient(create_app(setup.services), base_url=ORIGIN)
    client.auth = (USER, PASSWORD)
    client.headers["Origin"] = ORIGIN
    return client


def wait(client, job):
    for _ in range(300):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.01)
    raise AssertionError("job did not end")


# --- access

def test_login_required(setup):
    client = TestClient(create_app(setup.services))
    response = client.get("/api/apps")
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Basic")
    assert client.get("/", auth=(USER, "falsch")).status_code == 401
    assert client.get("/", auth=("root", PASSWORD)).status_code == 401
    assert client.get("/static/app.js").status_code == 401


def test_changing_requests_need_the_own_origin(client):
    body = {"auto_update": True, "backup_override": None}
    assert client.put("/api/apps/brau-app/settings", json=body, headers={"Origin": "http://evil.example"}).status_code == 403
    del client.headers["Origin"]
    assert client.put("/api/apps/brau-app/settings", json=body).status_code == 403
    assert client.get("/api/apps").status_code == 200  # reading needs no Origin


def test_security_headers(client):
    response = client.get("/")
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/apps").headers["cache-control"] == "no-store"


@pytest.mark.parametrize("path", ["/", "/add", "/apps/brau-app"])
def test_every_view_is_the_same_page(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert '<script src="/static/app.js" defer></script>' in response.text


# --- reading

def test_overview(client):
    [app] = client.get("/api/apps").json()
    assert app["name"] == "brau-app"
    assert app["title"] == "Brau-App"
    assert app["running"] is True
    assert app["installed_version"] == "v1.0.0"
    assert app["backup_rule"] == {"schedule": "on_change", "quiet": "1h", "max_delay": "4h"}
    assert app["backup_rule_source"] == "app"
    assert app["problems"] == []
    assert app["job"] is None


def test_problems_are_listed(client, setup):
    (setup.paths.nas_dir / MARKER).unlink()
    setup.services.store.put_app_state("brau-app", AppState(last_error="NAS nicht eingebunden", update_error="ghcr.io answered 500",
                                                            latest_version="v1.1.0"))
    [app] = client.get("/api/apps").json()
    assert [p["kind"] for p in app["problems"]] == ["nas", "backup", "update"]
    assert app["update_available"] is True
    assert client.get("/api/status").json()["nas_mounted"] is False


def test_details_versions_and_log(client):
    details = client.get("/api/apps/brau-app").json()
    assert details["backups"] == []
    assert details["settings"] == {"BASIC_AUTH_USER": "robert"}  # never the secret one
    assert details["backup_rule_of_app"]["schedule"] == "on_change"
    versions = client.get("/api/apps/brau-app/versions").json()["versions"]
    assert [v["version"] for v in versions] == ["v2.0.0", "v1.1.0", "v1.0.0", "v0.9.0"]
    assert [v["version"] for v in versions if v["older"]] == ["v0.9.0"]
    assert [v["version"] for v in versions if v["installed"]] == ["v1.0.0"]
    assert "Aufnahme von brau-app v1.0.0" in client.get("/api/apps/brau-app/update-log").text


def test_unknown_app(client):
    response = client.get("/api/apps/nope")
    assert response.status_code == 404
    assert response.json()["error"] == "Die App „nope“ ist nicht aufgenommen."


def test_registry_versions(client):
    assert client.get("/api/registry/versions", params={"image": OTHER_IMAGE}).json() == ["v3.0.0"]
    response = client.get("/api/registry/versions", params={"image": "ghcr.io/robert2611/missing"})
    assert response.status_code == 502
    assert "Versionen ließen sich nicht abrufen" in response.json()["error"]


# --- changing

def test_settings(client, setup):
    body = {"auto_update": True, "backup_override": {"schedule": "daily", "time": "02:30"}}
    app = client.put("/api/apps/brau-app/settings", json=body).json()
    assert app["auto_update"] is True
    assert app["backup_rule"] == {"schedule": "daily", "time": "02:30"}
    assert app["backup_rule_source"] == "custom"
    saved = load_config(setup.paths).apps["brau-app"]
    assert saved.backup_override == {"schedule": "daily", "time": "02:30"}
    client.put("/api/apps/brau-app/settings", json={"auto_update": False, "backup_override": None})
    assert load_config(setup.paths).apps["brau-app"].backup_override is None


def test_invalid_rule(client):
    body = {"auto_update": False, "backup_override": {"schedule": "on_change", "quiet": "eine Stunde", "max_delay": "4h"}}
    response = client.put("/api/apps/brau-app/settings", json=body)
    assert response.status_code == 400
    assert response.json()["error"].startswith("Die Sicherungsregel ist ungültig")


def test_an_invalid_request(client):
    response = client.put("/api/apps/brau-app/settings", json={"backup_override": None})
    assert response.status_code == 400
    assert response.json()["error"].startswith("Ungültige Anfrage: auto_update")


def test_settings_while_the_app_is_busy(client, setup):
    with setup.services.locks.hold("brau-app"):
        response = client.put("/api/apps/brau-app/settings", json={"auto_update": True, "backup_override": None})
    assert response.status_code == 409


def test_backup_and_verify(client, setup):
    job = wait(client, client.post("/api/apps/brau-app/backup").json())
    assert job["status"] == "done", job
    assert job["result"]["outcome"] == "created"
    [backup] = client.get("/api/apps/brau-app").json()["backups"]
    assert backup["reason"] == "manual"
    result = client.post(f"/api/apps/brau-app/backups/{backup['file']}/verify").json()
    assert result["ok"] is True
    again = wait(client, client.post("/api/apps/brau-app/backup").json())
    assert again["result"]["outcome"] == "unchanged"


def test_backups_newest_first(client, setup):
    wait(client, client.post("/api/apps/brau-app/backup").json())
    db = sqlite3.connect(setup.paths.app_files("brau-app").data_dir / "brau.sqlite3")
    db.execute("INSERT INTO t VALUES (2)")
    db.commit()
    db.close()
    second = wait(client, client.post("/api/apps/brau-app/backup").json())
    backups = client.get("/api/apps/brau-app").json()["backups"]
    assert len(backups) == 2
    assert backups[0]["file"] == second["result"]["file"]


@pytest.mark.parametrize("file", ["nonexistent.sqlite3", "20261221T120000Z_v1.0.0.sqlite3", "..config.json"])
def test_verify_an_unknown_backup(client, file):
    response = client.post(f"/api/apps/brau-app/backups/{file}/verify")
    assert response.status_code == 404
    assert response.json()["error"] == "Die Sicherung wurde nicht gefunden."


def test_a_path_in_the_name_matches_no_route(client):
    response = client.post("/api/apps/brau-app/backups/..%2F..%2Fconfig.json/verify")
    assert response.status_code == 404
    assert response.json() == {"error": "Nicht gefunden."}


def test_verify_without_nas(client, setup):
    wait(client, client.post("/api/apps/brau-app/backup").json())
    [backup] = client.get("/api/apps/brau-app").json()["backups"]
    (setup.paths.nas_app_dir("brau-app") / backup["file"]).unlink()  # gone, e.g. NAS not mounted
    response = client.post(f"/api/apps/brau-app/backups/{backup['file']}/verify")
    assert response.status_code == 404


def test_failed_backup(client, setup):
    (setup.paths.nas_dir / MARKER).unlink()
    job = wait(client, client.post("/api/apps/brau-app/backup").json())
    assert job["status"] == "failed"
    assert "NAS nicht eingebunden" in job["error"]


def test_update(client, setup):
    job = wait(client, client.post("/api/apps/brau-app/update", json={"version": "v1.1.0"}).json())
    assert job["status"] == "done", job
    assert job["steps"][0] == "Image v1.1.0 wird geladen"
    assert "Sicherung vor dem Update" in job["steps"]
    assert load_config(setup.paths).apps["brau-app"].installed_version == "v1.1.0"


def test_update_asks_for_new_settings(client, setup):
    job = wait(client, client.post("/api/apps/brau-app/update", json={"version": "v2.0.0"}).json())
    assert job["status"] == "failed"
    assert job["result"]["needs_settings"] == [{"name": "BREWERY_NAME", "label": "Name der Brauerei", "secret": False}]
    job = wait(client, client.post("/api/apps/brau-app/update",
                                   json={"version": "v2.0.0", "values": {"BREWERY_NAME": "Hausbrauerei"}}).json())
    assert job["status"] == "done", job
    assert load_config(setup.paths).apps["brau-app"].settings["BREWERY_NAME"] == "Hausbrauerei"


def test_unhealthy_update(paths):
    setup = make_setup(paths, health_status=500)
    client = TestClient(create_app(setup.services), base_url=ORIGIN)
    client.auth, client.headers["Origin"] = (USER, PASSWORD), ORIGIN
    job = wait(client, client.post("/api/apps/brau-app/update", json={"version": "v1.1.0"}).json())
    assert job["status"] == "failed"
    assert "Health-Check" in job["error"]
    assert "Nicht gesund" in job["output"]


def test_add(client, setup):
    job = wait(client, client.post("/api/inspect", json={"image": OTHER_IMAGE, "version": "v3.0.0"}).json())
    assert job["status"] == "done", job
    assert job["result"]["name"] == "finanzprognose"
    assert job["result"]["default_port"] == 8082
    assert job["result"]["already_added"] is False
    assert [s["name"] for s in job["result"]["settings"]] == ["BASIC_AUTH_USER", "BASIC_AUTH_PASSWORD"]
    body = {"image": OTHER_IMAGE, "version": "v3.0.0", "port": 18082, "auto_update": True,
            "values": {"BASIC_AUTH_USER": "robert", "BASIC_AUTH_PASSWORD": "x"}}
    job = wait(client, client.post("/api/apps", json=body).json())
    assert job["status"] == "done", job
    assert job["result"] == {"name": "finanzprognose", "healthy": True, "log": job["result"]["log"]}
    assert load_config(setup.paths).apps["finanzprognose"].auto_update is True


def test_add_refuses_a_taken_port(client):
    body = {"image": OTHER_IMAGE, "version": "v3.0.0", "port": 8081, "values": {"BASIC_AUTH_USER": "a", "BASIC_AUTH_PASSWORD": "b"}}
    job = wait(client, client.post("/api/apps", json=body).json())
    assert job["status"] == "failed"
    assert "Port 8081 nutzt schon die App „brau-app“" in job["error"]


def test_inspect_an_added_app(client):
    job = wait(client, client.post("/api/inspect", json={"image": IMAGE, "version": "v1.0.0"}).json())
    assert job["result"]["already_added"] is True


def test_inspect_an_unknown_image(client):
    job = wait(client, client.post("/api/inspect", json={"image": IMAGE, "version": "v9.9.9"}).json())
    assert job["status"] == "failed"
    assert "ließ sich nicht laden" in job["error"]


def test_format_duration():
    assert [format_duration(timedelta(seconds=s)) for s in (90, 1800, 3600, 86400, 5400)] == ["90s", "30m", "1h", "1d", "90m"]



# --- app-host itself

def test_self_state(client, setup):
    assert client.get("/api/self").json() == {"version": "1.0.0", "editable": False, "previous_version": None}
    assert client.get("/api/self/latest").json() == {"version": "1.1.0", "newer": True}


def test_self_latest_without_github(client, setup):
    setup.services.self_updater.client = github([], status=503)
    response = client.get("/api/self/latest")
    assert response.status_code == 502
    assert "ließen sich nicht abrufen" in response.json()["error"]


def test_self_update(client, setup):
    job = wait(client, client.post("/api/self/update", json={}).json())
    assert job["status"] == "done", job
    assert job["result"] == {"version": "1.1.0", "restarting": True}
    assert job["steps"][-1] == "app-host startet neu, sobald keine App mehr beschäftigt ist"
    assert setup.restarts == ["1.1.0"]
    assert client.get("/api/self").json()["previous_version"] == "1.0.0"


def test_self_update_back(client, setup):
    keep(setup.paths, "0.9.0")
    job = wait(client, client.post("/api/self/update", json={"previous": True}).json())
    assert job["result"]["version"] == "0.9.0"
    assert setup.restarts == ["0.9.0"]


def test_self_update_that_does_not_start(client, setup):
    setup.pip.broken.add("1.1.0")
    job = wait(client, client.post("/api/self/update", json={}).json())
    assert job["status"] == "failed"
    assert job["error"].endswith("Version 1.0.0 wurde wieder installiert.")
    assert setup.restarts == []
    assert setup.pip.installed == "1.0.0"


def test_one_self_update_at_a_time(client, setup):
    release = threading.Event()
    real_runner = setup.pip

    def slow(args, timeout):
        release.wait(5)
        return real_runner(args, timeout)

    setup.services.self_updater.runner = slow
    first = client.post("/api/self/update", json={}).json()
    second = client.post("/api/self/update", json={})
    assert second.status_code == 409
    assert second.json()["error"] == "Ein Update von app-host läuft schon."
    release.set()
    assert wait(client, first)["status"] == "done"


def test_restart_waits_until_no_app_is_busy(setup):
    locks = setup.services.locks
    exited = threading.Event()
    with locks.hold("brau-app"):  # e.g. a backup is running
        thread = restart_when_idle(setup.services.store, locks, delay=0, exit=exited.set)
        assert not exited.wait(0.2)
    assert exited.wait(2)
    thread.join(2)
    with locks.try_hold("brau-app") as held:
        assert not held  # nothing starts before the process is gone


def test_status_shows_a_failed_config_backup(client, setup):
    assert client.get("/api/status").json()["config_backup_error"] is None
    setup.services.config_backup = ConfigBackup(setup.paths, error="Die Konfiguration ließ sich nicht aufs NAS schreiben: Permission denied")
    assert client.get("/api/status").json()["config_backup_error"].startswith("Die Konfiguration")
