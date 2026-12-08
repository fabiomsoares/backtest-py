"""Browser coverage for the local setup workflow."""

import os
import socket
import threading
import time

import pytest

pytest.importorskip("fastapi", reason="Install the api extra to run UI tests")
pytest.importorskip("playwright.sync_api", reason="Install the test-ui extra to run UI tests")

import uvicorn
from playwright.sync_api import expect, sync_playwright

from api.app import create_app


@pytest.fixture
def local_url(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(tmp_path / "ui.sqlite3"), log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started, "local test server did not start"
        yield "http://127.0.0.1:{}".format(port)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
        assert not thread.is_alive(), "local test server did not stop"


def test_setup_workflow_and_execution_gate(local_url):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None,
            headless=True,
        )
        try:
            page = browser.new_page()
            page.goto(local_url)
            expect(page.get_by_text("Consecutive candle limit — planned")).to_be_visible()
            expect(page.get_by_role("button", name="Run backtest")).to_be_disabled()
            page.get_by_label("Setup name").fill("XP WIN M15")
            page.get_by_label("HTTPS Parquet URL").fill("https://example.com/WIN$NM15.parquet")
            page.get_by_label("Start date").fill("2025-02-01")
            page.get_by_label("End date").fill("2025-01-01")
            page.get_by_label("Maximum positions and orders").fill("1")
            page.get_by_label("Maximum daily losses").fill("2")
            page.get_by_label("Maximum daily wins").fill("3")
            page.get_by_role("button", name="Save setup").click()
            expect(page.locator("#form-message")).to_contain_text("start date must not be after")
            expect(page.get_by_text("No saved setups yet.")).to_be_visible()
            page.get_by_label("End date").fill("2025-03-01")
            page.get_by_role("button", name="Save setup").click()
            expect(page.locator("#form-message")).to_contain_text("Setup saved locally")
            page.reload()
            page.get_by_text("XP WIN M15", exact=True).click()
            expect(page.get_by_text("https://example.com/WIN$NM15.parquet")).to_be_visible()
            expect(page.get_by_text("XP · WIN$NBRL · 15 minutes · DateTime_UTC")).to_be_visible()
            expect(page.get_by_role("button", name="Run backtest")).to_be_disabled()
        finally:
            browser.close()
