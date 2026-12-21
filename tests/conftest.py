"""Browser tests with Playwright and Chromium.

CI installs Chromium with `python -m playwright install --with-deps chromium`.
Elsewhere CHROMIUM_PATH can point to an installed Chromium instead.
"""

import os

import pytest


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright  # only the browser tests need it

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    context = browser.new_context(locale="de-DE", timezone_id="Europe/Berlin")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(error))
    yield page
    context.close()
    assert errors == []
