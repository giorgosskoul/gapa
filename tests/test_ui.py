"""Browser tests: drive the real pages in Chrome (Playwright) against a real server with an empty database.

The server runs with GAPA_OFFLINE=1 (no Claude, no exchange rates, no Claude Code logs) on a temporary data folder.
Skipped when Google Chrome is not installed. Run only these with: uv run pytest tests/test_ui.py
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parents[1]


def _real_urlopen():
    """
    The real urlopen (conftest blocks it inside tests; the UI tests only talk to their own local server).

    :return: urlopen function
    """
    import importlib

    return importlib.reload(urllib.request).urlopen


@pytest.fixture(scope="module")
def server():
    """
    Start GAPA on a free port with an empty temporary data folder; stop it afterwards.

    :return: Base URL
    """
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    data = tempfile.mkdtemp(prefix="gapa-ui-")
    env = {**os.environ, "GAPA_DATA_DIR": data, "GAPA_OFFLINE": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "gapa.app:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env
    )
    base = f"http://127.0.0.1:{port}"
    urlopen = _real_urlopen()
    for _ in range(100):
        try:
            urlopen(base + "/health", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("server did not start")
    yield base
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    """
    Installed Google Chrome, headless.

    :return: Playwright browser
    """
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception as exc:  # Chrome not installed
            if os.environ.get("CI"):  # on GitHub the browser tests must run, never silently skip
                pytest.fail(f"Google Chrome not available: {exc}")
            pytest.skip(f"Google Chrome not available: {exc}")
        yield b
        b.close()


@pytest.fixture
def page(browser):
    """
    A fresh browser tab (own localStorage) per test, with JavaScript errors turned into test failures.

    :param browser: Playwright browser
    :return: Page
    """
    ctx = browser.new_context(viewport={"width": 1300, "height": 1000})
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda d: d.accept())  # confirm() dialogs say yes
    yield pg
    ctx.close()
    assert not errors, f"JavaScript errors: {errors}"


def api(base: str, path: str) -> dict:
    """
    GET a JSON API from the test server.

    :param base: Base URL
    :param path: Path
    :return: Parsed JSON
    """
    with _real_urlopen()(base + path, timeout=5) as r:
        return json.load(r)


def home_kpi(page, card: str, label: str) -> str:
    """
    Value of a KPI tile on the Home page.

    :param page: Playwright page
    :param card: '#exp' or '#gym'
    :param label: Tile label, e.g. 'Today'
    :return: Text of the value
    """
    return page.locator(f"{card} .kpi").filter(has=page.locator("small", has_text=label)).locator("b").inner_text()


def tile(page, label: str) -> str:
    """
    Value of a tile on the Expenses page.

    :param page: Playwright page
    :param label: Start of the tile label, e.g. 'Total this'
    :return: Text of the value
    """
    return page.locator("#tiles .tile").filter(has=page.locator(".k", has_text=label)).locator(".v").inner_text()


def test_home_quick_add_matches_the_expenses_tab(server, page):
    """Add three expenses from the Home card (comma decimals too), then check every total on the Expenses tab."""
    page.goto(server + "/")
    page.wait_for_selector("#quick")
    for amount, category, note in (("12,34", "Delivery", "pizza"), ("0.10", "Super Market", ""), ("0.20", "Super Market", "")):
        page.locator("#quick [data-qc]", has_text=category).click()
        page.fill("#quick [name=amount]", amount)
        page.fill("#quick [name=note]", note)
        page.click("#quick button.primary")
        page.wait_for_function("document.querySelector('#quick [name=amount]').value === ''")
    assert home_kpi(page, "#exp", "Today") == "€12.64"
    assert home_kpi(page, "#exp", "This month") == "€12.64"
    assert page.locator("#exp .todaylist span").count() == 3

    page.goto(server + "/expenses?view=month")
    page.wait_for_selector("#tiles .tile")
    assert tile(page, "Total this month") == "€12.64"
    today = api(server, "/api/expenses")["today"]
    assert page.locator(f'.day[data-day="{today}"] .full').inner_text() == "€12.64"
    delivery = page.locator(".cat-row").filter(has_text="Delivery")
    assert delivery.locator(".amt").inner_text() == "€12.34"

    page.click("#kindSeg button[data-k=week]")
    page.wait_for_selector(".week")
    assert tile(page, "Total this week") == "€12.64"


def test_week_quick_add_and_dialog_edit_update_everything(server, page):
    before = api(server, "/api/expenses")["summary"]["total_cents"]
    today = api(server, "/api/expenses")["today"]
    page.goto(server + "/expenses?view=week")
    form = page.locator(f'.qa[data-qa="{today}"]')
    form.wait_for()
    form.locator("[name=amount]").fill("5")
    form.locator("[name=cat]").select_option(label="🚇 Transport")
    form.locator("[name=note]").fill("metro card")
    form.locator("[name=amount]").press("Enter")
    page.wait_for_function(f"document.querySelector('#tiles .tile .v').textContent !== '{'€%.2f' % (before / 100)}'")
    total = before + 500
    assert tile(page, "Total this week") == "€%.2f" % (total / 100)
    assert page.locator(f'.wday .it[data-open="{today}"]').filter(has_text="metro card").count() == 1

    # open it from the week view and change 5 -> 7.50 in the dialog
    page.locator(f'.wday .it[data-open="{today}"]').filter(has_text="metro card").click()
    page.fill("#amount", "7.50")
    page.click("#saveBtn")
    page.click("#dayClose")
    total += 250
    page.wait_for_function(f"document.querySelector('#tiles .tile .v').textContent === '{'€%.2f' % (total / 100)}'")
    assert api(server, "/api/expenses")["summary"]["total_cents"] == total

    page.goto(server + "/")
    page.wait_for_selector("#quick")
    assert home_kpi(page, "#exp", "This month") == "€%.2f" % (total / 100)


def test_invalid_amount_is_not_saved(server, page):
    before = api(server, "/api/expenses")["summary"]["count"]
    page.goto(server + "/")
    page.wait_for_selector("#quick")
    page.fill("#quick [name=amount]", "abc")
    page.click("#quick button.primary")
    page.wait_for_timeout(300)
    assert api(server, "/api/expenses")["summary"]["count"] == before


def test_gym_add_exercise_save_session_and_drafts(server, page):
    page.goto(server + "/gym")
    page.wait_for_selector("details.muscle")
    page.fill("form.add-ex[data-m=chest] [name=name]", "Chest Press")
    page.press("form.add-ex[data-m=chest] [name=name]", "Enter")
    card = page.locator(".ex").filter(has_text="Chest Press")
    card.wait_for()
    assert page.locator(".set .tap").count() == 0  # the ±2.5 buttons are gone
    card.locator("[data-act=setsMinus]").click()  # 3 sets -> 2
    kg = card.locator("input[data-f=kg]")
    reps = card.locator("input[data-f=reps]")
    assert kg.count() == 2
    kg.nth(0).fill("40")
    reps.nth(0).fill("10")
    kg.nth(1).fill("42,5")
    reps.nth(1).fill("8")
    card.locator("[data-act=save]").click()
    page.wait_for_selector(".ex .last b")
    assert "42.5 kg" in page.locator(".ex").filter(has_text="Chest Press").locator(".last").inner_text()

    gym_id = api(server, "/api/gym")["gyms"][0]["id"]
    ex = api(server, f"/api/gym/gyms/{gym_id}")["muscles"][0]["exercises"][0]
    assert ex["latest"]["sets"] == [{"kg": 40.0, "reps": 10}, {"kg": 42.5, "reps": 8}]

    # an unsaved value survives a reload (kept on the device)
    card = page.locator(".ex").filter(has_text="Chest Press")
    card.locator("input[data-f=kg]").nth(0).fill("45")
    page.reload()
    page.wait_for_selector(".ex")
    assert page.locator(".ex").filter(has_text="Chest Press").locator("input[data-f=kg]").nth(0).input_value() == "45"
    assert len(api(server, f"/api/gym/exercises/{ex['id']}/sessions")) == 1  # but nothing was saved

    # the Home card sees the session
    page.goto(server + "/")
    page.wait_for_selector("#gym .kpi")
    assert home_kpi(page, "#gym", "This week") == "2 sets"
    assert home_kpi(page, "#gym", "Last workout") == "today"


def test_every_page_renders_without_errors(server, page):
    for path in ("/", "/calendar", "/checkin", "/usage", "/digest", "/papers", "/gym", "/expenses", "/expenses?view=week"):
        page.goto(server + path)
        page.wait_for_load_state("networkidle")
        assert page.locator("aside#nav a.item").count() == 8
        assert page.locator("aside#nav a.item").first.inner_text().strip().endswith("Home")
