"""Browser coverage for the local setup workflow."""

import os
import json
import socket
import sqlite3
import threading
import time
from datetime import datetime, timezone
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
                json.dumps(
                    {
                        "id": identifier,
                        "result": "historical",
                        "balance_history": [
                            {
                                "account_id": "account-1",
                                "timestamp": "2025-01-01T10:00:00Z",
                                "equity": "10",
                            },
                            {
                                "account_id": "account-1",
                                "timestamp": "2025-01-01T11:00:00Z",
                                "equity": "12",
                            },
                            {
                                "account_id": "account-2",
                                "timestamp": "2025-01-01T11:00:00Z",
                                "equity": "5",
                            },
                        ],
                        "trades": [
                            {
                                "timestamp": "2025-01-01T11:00:00Z",
                                "pair_code": "WIN$N",
                                "side": 1,
                                "volume": "1",
                                "entry_price": "100",
                                "exit_price": "110",
                                "net_pnl": "2",
                            }
                        ],
                    }
                ),
            ),
        )
        connection.execute(
            "INSERT INTO simulation_results VALUES (?, ?, ?, ?, ?)",
            (str(uuid4()), "2024-01-01", "0", "{}", json.dumps({"result": "no history"})),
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
            consecutive = page.locator("#algorithm details").filter(
                has_text="Consecutive candle limit — planned"
            )
            expect(consecutive).to_be_visible()
            one_bar = page.locator("#algorithm details").filter(
                has_text="One-bar momentum — implemented"
            )
            expect(one_bar).to_be_visible()
            expect(page.locator("#algorithm pre")).to_have_count(5)
            consecutive.locator("summary").click()
            expect(consecutive.locator("pre")).to_be_visible()
            expect(consecutive.locator("pre")).to_contain_text("not been defined")
            one_bar.locator("summary").click()
            expect(one_bar.locator("pre")).to_contain_text("Open a long position")
            expect(page.locator("#setups button")).to_have_count(0)
            page.get_by_label("Setup name").fill("Other broker SMA")
            page.get_by_label("Broker", exact=True).fill("Other broker")
            page.get_by_label("Trading pair", exact=True).fill("BTCUSD")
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
            page.get_by_label("Broker", exact=True).fill("XP")
            page.get_by_label("Trading pair", exact=True).fill("WIN$NBRL")
            page.get_by_label("Start date").fill("2025-01-01")
            page.get_by_label("End date").fill("2025-02-01")
            page.get_by_label("Max Positions").fill("1")
            page.get_by_label("Max Daily Losses").fill("2")
            page.get_by_label("Max Daily Wins").fill("3")
            page.get_by_label("Data source").select_option("upload")
            page.get_by_label("Parquet file (maximum 100 MiB)").set_input_files(parquet)
            page.get_by_role("button", name="Save setup").click()
            expect(page.get_by_text("Uploaded candles", exact=True)).to_be_visible()
            page.get_by_label("Optimization name").fill("WIN range")
            page.get_by_label("Backtest setup").select_option(label="Uploaded candles · WIN$NBRL")
            page.get_by_label("Optimize Consecutive Bars").check()
            page.get_by_label("Consecutive Bars start").fill("2")
            page.get_by_label("Consecutive Bars end").fill("6")
            page.get_by_label("Consecutive Bars step").fill("2")
            page.get_by_role("button", name="Save optimization draft").click()
            expect(page.get_by_text("WIN range · draft", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="Run optimization")).to_be_disabled()
            page.get_by_text("2025-01-01 · Payoff: 5").click()
            page.get_by_role("button", name="Load full result").click()
            expect(page.get_by_text('"result": "historical"', exact=False)).to_be_visible()
            expect(
                page.get_by_role("img", name="Equity over time for account account-1")
            ).to_be_visible()
            assert page.locator("svg polyline").get_attribute("points") == "10,230 790,10"
            expect(page.get_by_role("cell", name="Long", exact=True)).to_be_visible()
            page.get_by_label("Account", exact=True).select_option("account-2")
            expect(
                page.get_by_role("img", name="Equity over time for account account-2")
            ).to_be_visible()
            assert page.locator("svg circle").count() == 1
            expect(
                page.get_by_text(
                    "OHLC charts and signal debugging are not implemented", exact=False
                )
            ).to_be_visible()
            page.get_by_text("2024-01-01 · Payoff: 0").click()
            empty = page.locator("#results details").filter(has_text="2024-01-01 · Payoff: 0")
            empty.get_by_role("button", name="Load full result").click()
            expect(
                empty.get_by_text("No balance history was saved for this result.")
            ).to_be_visible()
            expect(
                empty.get_by_text("No closed trades were saved for this result.")
            ).to_be_visible()
            expect(page.locator("#setups button:disabled")).to_have_count(2)
            page.get_by_role("button", name="Sign out").click()
            expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
            assert page.request.get(local_url + "/api/setups").status == 401
        finally:
            browser.close()


def test_user_runs_uploaded_backtest_and_browses_persisted_result(local_url, tmp_path):
    parquet = tmp_path / "causal.parquet"
    pq.write_table(
        pa.table(
            {
                "DateTime_UTC": [
                    datetime(2025, 1, 31, 23, minute, tzinfo=timezone.utc)
                    for minute in (55, 58, 59)
                ],
                "open": [100, 120, 140],
                "high": [110, 130, 150],
                "low": [100, 120, 140],
                "close": [110, 130, 150],
                "volume": [1, 1, 1],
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
            page.get_by_label("Password").fill("test-only-password")
            page.get_by_role("button", name="Sign in").click()
            page.get_by_label("Rules broker").fill("XP")
            page.get_by_label("Rules trading pair").fill("WIN")
            page.get_by_label("Settlement currency (3-letter code)").fill("BRL")
            page.get_by_label("Price tick size").fill("5")
            page.get_by_label("Value per tick and contract").fill("1")
            page.get_by_label("Margin per contract").fill("155")
            page.get_by_label("Round-trip fee per contract").fill("0.5")
            page.get_by_label("Daily withholding on net profit (%)").fill("1")
            page.get_by_label("Monthly tax on net profit (%)").fill("20")
            page.get_by_label("Carry monthly losses forward").select_option("true")
            page.get_by_label("Carry unused withholding forward").select_option("true")
            page.get_by_label("Tax settlement").select_option("local_period_end")
            page.get_by_label("Partial-month tax").select_option("pending")
            page.get_by_label("Tax rounding").select_option("half_up")
            page.get_by_label("Currency decimal places").fill("2")
            page.get_by_role("button", name="Save or replace rule draft").click()
            expect(page.locator("#rules-message")).to_contain_text("Rules saved")
            page.get_by_label("Setup name").fill("Causal WIN")
            page.get_by_label("Algorithm").select_option("one-bar-momentum")
            page.get_by_label("Broker", exact=True).fill("XP")
            page.get_by_label("Trading pair", exact=True).fill("WIN")
            page.get_by_label("Initial balance").fill("0")
            page.get_by_label("Position mode").select_option("HEDGING")
            page.get_by_label("Allow negative balance").check()
            page.get_by_label("Data source").select_option("upload")
            page.get_by_label("Parquet file (maximum 100 MiB)").set_input_files(parquet)
            page.get_by_label("Bar duration (minutes)").fill("1")
            page.get_by_label("Start date").fill("2025-01-31")
            page.get_by_label("End date").fill("2025-01-31")
            page.get_by_label("Trading timezone (IANA)").fill("UTC")
            page.get_by_role("button", name="Save setup").click()
            page.locator("#setups").get_by_text("Causal WIN", exact=True).click()
            assert (
                page.request.get(local_url + "/api/setups").json()[0]["setup"]["position_mode"]
                == "HEDGING"
            )
            page.locator("#setups").get_by_role("button", name="Run backtest").click()
            expect(page.locator("#runs")).to_contain_text("completed", timeout=15000)
            page.locator("#runs summary").click()
            page.get_by_role("button", name="Load run result").click()
            expect(page.locator("#runs")).to_contain_text("Payoff: 2.80 BRL")
            expect(page.locator("#runs").get_by_role("img")).to_be_visible()
            expect(page.locator("#runs").get_by_role("heading", name="Orders")).to_be_visible()
            expect(
                page.locator("#runs").get_by_role("heading", name="Position history")
            ).to_be_visible()
            expect(
                page.locator("#runs").get_by_role("cell", name="3.5", exact=True).first
            ).to_be_visible()
            page.reload()
            expect(page.locator("#runs")).to_contain_text("completed")
            page.locator("#runs summary").click()
            page.get_by_role("button", name="Load run result").click()
            expect(page.locator("#runs")).to_contain_text("Payoff: 2.80 BRL")
        finally:
            browser.close()


def test_wdo_m4_multiple_setups_and_execution_gate(local_url, tmp_path):
    provided = os.environ.get("BACKTEST_TEST_WDO_PARQUET")
    if provided:
        parquet = provided
    else:
        parquet = str(tmp_path / "wdo.parquet")
        pq.write_table(
            pa.table(
                {
                    "DateTime_UTC": ["2020-01-07T12:00:00Z"],
                    "open": [4066],
                    "high": [4067],
                    "low": [4061],
                    "close": [4063.5],
                    "volume": [15576],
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
            page.get_by_label("Password").fill("test-only-password")
            page.get_by_role("button", name="Sign in").click()
            expect(page.get_by_text("Daily open comparison — planned")).to_be_visible()
            page.get_by_label("Rules broker").fill("XP")
            page.get_by_label("Rules trading pair").fill("WDO$N")
            page.get_by_label("Settlement currency (3-letter code)").fill("BRL")
            page.get_by_label("Price tick size").fill("0.5")
            page.get_by_label("Value per tick and contract").fill("5")
            page.get_by_label("Margin per contract").fill("155")
            page.get_by_label("Round-trip fee per contract").fill("2.50")
            page.get_by_label("Daily withholding on net profit (%)").fill("1")
            page.get_by_label("Monthly tax on net profit (%)").fill("20")
            page.get_by_label("Carry monthly losses forward").select_option("true")
            page.get_by_label("Carry unused withholding forward").select_option("true")
            page.get_by_label("Tax settlement").select_option("local_period_end")
            page.get_by_label("Partial-month tax").select_option("pending")
            page.get_by_label("Tax rounding").select_option("half_up")
            page.get_by_label("Currency decimal places").fill("2")
            page.get_by_role("button", name="Save or replace rule draft").click()
            expect(page.get_by_text("XP · WDO$N", exact=True)).to_be_visible()
            page.get_by_label("Algorithm").select_option("daily-open-comparison")
            page.get_by_label("Setup name").fill("WDO M4 one contract")
            page.get_by_label("Broker", exact=True).fill("XP")
            page.get_by_label("Trading pair", exact=True).fill("WDO$N")
            page.get_by_label("Initial balance").fill("0")
            page.get_by_label("Allow negative balance").check()
            page.get_by_label("HTTPS Parquet URL", exact=True).fill(
                "https://www.fabiosoares.com/iamt5/WDO$NM4_Consolidated_Enhanced.parquet"
            )
            page.get_by_label("Bar duration (minutes)").fill("4")
            page.get_by_label("Start date").fill("2020-01-07")
            page.get_by_label("End date").fill("2026-12-04")
            page.get_by_label("Hard-close time").fill("17:28")
            page.get_by_role("button", name="Save setup").click()
            expect(page.get_by_text("WDO M4 one contract", exact=True)).to_be_visible()

            page.get_by_label("Setup name").fill("WDO M4 two contracts")
            page.get_by_label("Volume", exact=True).fill("2")
            page.get_by_label("Data source").select_option("upload")
            page.get_by_label("Parquet file (maximum 100 MiB)").set_input_files(parquet)
            page.get_by_role("button", name="Save setup").click()
            expect(page.get_by_text("WDO M4 two contracts", exact=True)).to_be_visible()
            setups = page.request.get(local_url + "/api/setups").json()
            assert len(setups) == 2
            by_name = {record["setup"]["name"]: record["setup"] for record in setups}
            first = by_name["WDO M4 one contract"]
            second = by_name["WDO M4 two contracts"]
            assert first["bar_minutes"] == 4 and first["trading_pair"] == "WDO$N"
            assert first["source"]["url"].endswith("WDO$NM4_Consolidated_Enhanced.parquet")
            assert first["initial_balance"] == "0" and first["allow_negative_balance"] is True
            assert first["parameters"]["hard_close_time"] == "17:28:00"
            assert first["parameters"]["volume"] == "1"
            assert second["parameters"]["volume"] == "2"
            assert second["source"]["kind"] == "upload"
            page.get_by_label("Optimization name").fill("WDO volume range")
            page.get_by_label("Backtest setup").select_option(label="WDO M4 one contract · WDO$N")
            page.get_by_label("Optimize Volume").check()
            page.get_by_label("Volume start").fill("1")
            page.get_by_label("Volume end").fill("3")
            page.get_by_label("Volume step").fill("0.5")
            page.get_by_role("button", name="Save optimization draft").click()
            expect(page.get_by_text("WDO volume range · draft", exact=True)).to_be_visible()
            draft = page.request.get(local_url + "/api/optimizations").json()[0]["draft"]
            assert draft["fitness"] == "recovery_factor"
            assert draft["ranges"]["volume"] == {"start": "1", "end": "3", "step": "0.5"}
            assert draft["interruption_policy"] == "resume"
            rules = page.request.get(local_url + "/api/trading-rules").json()
            assert len(rules) == 1
            assert rules[0]["rules"]["round_trip_fee_per_contract"] == "2.50"
            assert rules[0]["rules"]["carry_unused_withholding"] is True
            page.reload()
            expect(page.get_by_text("XP · WDO$N", exact=True)).to_be_visible()
            expect(page.get_by_text("WDO volume range · draft", exact=True)).to_be_visible()
            expect(page.locator("#setups button:disabled")).to_have_count(2)
            assert (
                page.request.post(
                    local_url + "/api/runs", data={"setup_id": setups[0]["id"]}
                ).status
                == 422
            )
            assert page.request.post(local_url + "/api/optimization-runs").status == 503
        finally:
            browser.close()


def test_historical_trade_pagination_and_invalid_balance(local_url, tmp_path):
    with sqlite3.connect(tmp_path / "results.sqlite3") as connection:
        connection.execute(
            "INSERT INTO simulation_results VALUES (?, ?, ?, ?, ?)",
            (
                str(uuid4()),
                "2026-01-01",
                "7",
                "{}",
                json.dumps(
                    {
                        "balance_history": [
                            {"account_id": "a", "timestamp": "invalid", "equity": "1"}
                        ],
                        "trades": [{"pair_code": "WIN$N", "side": 1}] * 101,
                    }
                ),
            ),
        )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None,
            headless=True,
        )
        try:
            page = browser.new_page()
            page.goto(local_url)
            page.get_by_label("Password").fill("test-only-password")
            page.get_by_role("button", name="Sign in").click()
            result = page.locator("#results details").filter(has_text="2026-01-01 · Payoff: 7")
            result.locator("summary").click()
            result.get_by_role("button", name="Load full result").click()
            expect(
                result.get_by_text("Cannot display wealth: the saved balance history is invalid.")
            ).to_be_visible()
            assert result.locator("tbody tr").count() == 100
            result.get_by_role("button", name="Show more trades").click()
            assert result.locator("tbody tr").count() == 101
            expect(result.get_by_role("button", name="Show more trades")).to_be_hidden()
        finally:
            browser.close()
