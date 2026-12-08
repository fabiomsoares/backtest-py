"""Browser coverage for the local setup workflow."""

import os
import json
import socket
import sqlite3
import threading
import time
from uuid import uuid4

import pytest

pytest.importorskip("fastapi", reason="Install the api extra to run UI tests")
pytest.importorskip("playwright.sync_api", reason="Install the test-ui extra to run UI tests")

import uvicorn
import pyarrow as pa
import pyarrow.parquet as pq
from playwright.sync_api import expect, sync_playwright

from api.app import create_app


@pytest.fixture
def local_url(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKTEST_APP_PASSWORD", "test-only-password")
    results_path = tmp_path / "results.sqlite3"
    monkeypatch.setenv("BACKTEST_RESULTS_DB", str(results_path))
    identifier = str(uuid4())
    with sqlite3.connect(results_path) as connection:
        connection.execute(
            "CREATE TABLE simulation_results (id TEXT, completed_at TEXT, payoff TEXT, metrics_json TEXT, result_json TEXT)"
        )
        connection.execute(
            "INSERT INTO simulation_results VALUES (?, ?, ?, ?, ?)",
            (
                identifier,
                "2025-01-01",
                "5",
                json.dumps({"trades": 2}),
                json.dumps({"id": identifier, "result": "historical"}),
            ),
        )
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


def test_setup_workflow_and_execution_gate(local_url, tmp_path):
    parquet = tmp_path / "sample.parquet"
    pq.write_table(
        pa.table(
            {
                "DateTime_UTC": ["2025-01-01"],
                "open": [1],
                "high": [1],
                "low": [1],
                "close": [1],
                "volume": [1],
            }
        ),
        parquet,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None,
            headless=True,
        )
        try:
            page = browser.new_page()
            page.goto(local_url)
            expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
            assert page.request.get(local_url + "/api/setups").status == 401
            page.get_by_label("Password").fill("wrong")
            page.get_by_role("button", name="Sign in").click()
            expect(page.locator("#login-message")).to_contain_text("Invalid password")
            page.get_by_label("Password").fill("test-only-password")
            page.get_by_role("button", name="Sign in").click()
            expect(page.get_by_text("Consecutive candle limit — planned")).to_be_visible()
            expect(page.get_by_role("button", name="Run backtest")).to_be_disabled()
            page.get_by_label("Setup name").fill("Other broker SMA")
            page.get_by_label("Broker").fill("Other broker")
            page.get_by_label("Trading pair").fill("BTCUSD")
            page.get_by_label("Algorithm").select_option("simple-moving-average")
            expect(page.get_by_label("Fast window")).to_be_visible()
            expect(page.get_by_label("Max Positions")).to_have_count(0)
            page.get_by_label("HTTPS Parquet URL", exact=True).fill(
                "https://example.com/WIN$NM15.parquet"
            )
            page.get_by_label("Start date").fill("2025-02-01")
            page.get_by_label("End date").fill("2025-01-01")
            page.get_by_role("button", name="Save setup").click()
            expect(page.locator("#form-message")).to_contain_text("start date must not be after")
            expect(page.get_by_text("No saved setups yet.")).to_be_visible()
            page.get_by_label("End date").fill("2025-03-01")
            page.get_by_role("button", name="Save setup").click()
            expect(page.locator("#form-message")).to_contain_text("Setup saved locally")
            page.reload()
            page.get_by_text("Other broker SMA", exact=True).click()
            expect(page.get_by_text('"trading_pair": "BTCUSD"', exact=False)).to_be_visible()
            page.get_by_label("Algorithm").select_option("consecutive-limit")
            expect(page.get_by_label("Max Positions")).to_be_visible()
            page.get_by_label("Setup name").fill("Uploaded candles")
            page.get_by_label("Broker").fill("XP")
            page.get_by_label("Trading pair").fill("WIN$NBRL")
            page.get_by_label("Start date").fill("2025-01-01")
            page.get_by_label("End date").fill("2025-02-01")
            page.get_by_label("Max Positions").fill("1")
            page.get_by_label("Max Daily Losses").fill("2")
            page.get_by_label("Max Daily Wins").fill("3")
            page.get_by_label("Data source").select_option("upload")
            page.get_by_label("Parquet file (maximum 100 MiB)").set_input_files(parquet)
            page.get_by_role("button", name="Save setup").click()
            expect(page.get_by_text("Uploaded candles", exact=True)).to_be_visible()
            page.get_by_text("2025-01-01 · Payoff: 5").click()
            page.get_by_role("button", name="Load full result").click()
            expect(page.get_by_text('"result": "historical"', exact=False)).to_be_visible()
            expect(page.get_by_role("button", name="Run backtest")).to_be_disabled()
            page.get_by_role("button", name="Sign out").click()
            expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
            assert page.request.get(local_url + "/api/setups").status == 401
        finally:
            browser.close()
