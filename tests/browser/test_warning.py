"""The warning component of app-host-client (static/warning.js)."""

import json
from datetime import UTC, datetime

import pytest
from app_host_client import StatusView, warning_js
from app_host_client.status import UNREACHABLE, Problem

ORIGIN = "http://app.test"
PAGE = """<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<script src="/app-host-warning.js" defer></script></head>
<body><app-host-warning src="/app-host-status"></app-host-warning></body></html>"""


def open_page(page, status: dict | None, status_code=200):
    """The page of an app with the component; /app-host-status answers status."""
    page.route(f"{ORIGIN}/", lambda route: route.fulfill(body=PAGE, content_type="text/html"))
    page.route(f"{ORIGIN}/app-host-warning.js",
               lambda route: route.fulfill(body=warning_js(), content_type="text/javascript"))
    page.route(f"{ORIGIN}/app-host-status",
               lambda route: route.fulfill(status=status_code, body=json.dumps(status), content_type="application/json"))
    page.goto(f"{ORIGIN}/")
    page.wait_for_function("customElements.get('app-host-warning') !== undefined")


def shown(page) -> str:
    """The visible text of the component, inside its shadow root."""
    return page.evaluate("document.querySelector('app-host-warning').shadowRoot.lastElementChild.innerText")


def wait_rendered(page, ok: bool):
    page.wait_for_function(
        f"document.querySelector('app-host-warning').hasAttribute('ok') === {'true' if ok else 'false'}"
        " && document.querySelector('app-host-warning').shadowRoot !== null")


def test_nothing_is_shown_while_everything_is_fine(page):
    open_page(page, StatusView(problems=(), installed_version="v1.0.0", latest_version="v1.0.0").to_dict())
    wait_rendered(page, ok=True)
    assert shown(page).strip() == ""


def test_app_host_unreachable(page):
    open_page(page, UNREACHABLE.to_dict())
    wait_rendered(page, ok=False)
    assert "app-host ist nicht erreichbar" in shown(page)
    assert "noch keine erfolgreiche Sicherung" in shown(page)
    assert page.get_by_role("alert").count() == 1


def test_failed_backup_with_error_time_and_link(page):
    view = StatusView(problems=(Problem.NAS_NOT_MOUNTED, Problem.BACKUP_FAILED),
                      backup_error="NAS nicht eingebunden", last_backup_at=datetime(2026, 12, 20, 11, 0, tzinfo=UTC),
                      app_host_url="http://192.168.1.20:8090/apps/brau-app")
    open_page(page, view.to_dict())
    wait_rendered(page, ok=False)
    text = shown(page)
    assert "Das NAS ist nicht eingebunden" in text
    assert "Die letzte Sicherung ist fehlgeschlagen" in text
    assert "NAS nicht eingebunden" in text
    assert "20.12.2026, 12:00:00" in text  # local time of the browser
    link = page.get_by_role("link", name="app-host öffnen")
    assert link.get_attribute("href") == "http://192.168.1.20:8090/apps/brau-app"


def test_update_hint(page):
    view = StatusView(problems=(), installed_version="v1.0.0", latest_version="v1.1.0", update_available=True,
                      app_host_url="http://vm:8090/apps/brau-app")
    open_page(page, view.to_dict())
    wait_rendered(page, ok=False)
    assert "Version v1.1.0 ist verfügbar (installiert: v1.0.0)" in shown(page)
    assert page.get_by_role("alert").count() == 0  # a hint, no warning


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,x", None])
def test_only_http_links(page, url):
    open_page(page, {**UNREACHABLE.to_dict(), "app_host_url": url})
    wait_rendered(page, ok=False)
    assert page.get_by_role("link").count() == 0


def test_values_are_shown_as_text_never_as_html(page):
    error = '<img src=x onerror="window.injected=1"><b>fett</b>'
    view = StatusView(problems=(Problem.BACKUP_FAILED,), backup_error=error)
    open_page(page, view.to_dict())
    wait_rendered(page, ok=False)
    assert error in shown(page)
    assert page.evaluate("window.injected") is None
    assert page.evaluate("document.querySelector('app-host-warning').shadowRoot.querySelector('img, b')") is None


def test_an_error_of_the_app_endpoint_shows_nothing(page):
    open_page(page, None, status_code=500)
    page.wait_for_timeout(300)
    assert shown(page).strip() == ""
