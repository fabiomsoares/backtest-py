"""Local setup API tests."""

import io
import json
import os
import sqlite3
import stat
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("fastapi", reason="Install the api extra to run API tests")
pytest.importorskip("httpx", reason="Install the test-api extra to run API tests")

from fastapi.testclient import TestClient
import pyarrow as pa
import pyarrow.parquet as pq

from api.app import create_app
from api.auth import LocalAuth, SESSION_SECONDS

TEST_PASSWORD = "test-only-password"


@pytest.fixture(autouse=True)
def configured_password(monkeypatch, tmp_path):
    monkeypatch.setenv("BACKTEST_APP_PASSWORD", TEST_PASSWORD)
    monkeypatch.setenv("BACKTEST_RESULTS_DB", str(tmp_path / "results.sqlite3"))


def login(client):
    response = client.post("/api/auth/login", json={"password": TEST_PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def setup_data():
    return {
        "name": "WIN test",
        "algorithm": "consecutive-limit",
        "broker": "XP",
        "trading_pair": "WIN$NBRL",
        "source": {"kind": "url", "url": "https://example.com/WIN$NM15.parquet"},
        "start_date": "2025-01-01",
        "end_date": "2025-02-01",
        "parameters": {"max_positions": 1, "max_daily_losses": 2, "max_daily_wins": 3},
    }


def client_for(path):
    return TestClient(
        create_app(path), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)
    )


def test_setup_persists_across_application_restarts(tmp_path, setup_data):
    path = tmp_path / "setups.sqlite3"
    setup_data["position_mode"] = "HEDGING"
    with client_for(path) as client:
        login(client)
        catalog = client.get("/api/algorithms").json()
        assert {item["id"] for item in catalog} == {
            "consecutive-limit",
            "two-candle-limit",
            "simple-moving-average",
            "daily-open-comparison",
            "one-bar-momentum",
        }
        assert (
            next(item for item in catalog if item["id"] == "consecutive-limit")["status"]
            == "planned"
        )
        response = client.post("/api/setups", json=setup_data)
        assert response.status_code == 201
        if os.name == "posix":
            assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
        saved = response.json()
        assert saved["setup"]["source"]["url"] == setup_data["source"]["url"]
        assert saved["setup"]["bar_minutes"] == 1
        assert saved["setup"]["position_mode"] == "HEDGING"
        algorithm = client.get("/api/setups/{}/algorithm".format(saved["id"]))
        assert algorithm.status_code == 200
        assert algorithm.json()["version"] == 1
        source = "def on_bar(bar, state):\n    if bar.close > bar.open:\n        createPosition(size=1, direction=LONG)\n"
        invalid = client.put(
            "/api/setups/{}/algorithm".format(saved["id"]),
            json={"source": "import os"},
        )
        assert invalid.status_code == 422
        updated = client.put(
            "/api/setups/{}/algorithm".format(saved["id"]),
            json={"source": source},
        )
        assert updated.status_code == 200
        assert updated.json()["version"] == 2
        assert client.get("/api/setups/{}/algorithm".format(saved["id"])).json()["source"] == source
        saved = client.get("/api/setups/{}".format(saved["id"])).json()
    with client_for(path) as client:
        login(client)
        assert client.get("/api/setups").json() == [saved]
        response = client.post("/api/runs", json={"setup_id": saved["id"]})
        assert response.status_code == 422
        assert "Only one-bar momentum" in response.json()["detail"]


@pytest.mark.parametrize(
    "changes",
    [
        {"source": {"kind": "url", "url": "http://example.com/file"}},
        {"source": {"kind": "url", "url": "https://user:password@example.com/file"}},
        {"source": {"kind": "url", "url": "https://example.com/file#fragment"}},
        {"start_date": "2025-03-01"},
        {"timezone": "Not/A_Real_Zone"},
        {"bar_minutes": 4, "working_timeframe_minutes": 5},
        {
            "bar_minutes": 4,
            "algorithm_source": (
                "def on_bar(bar, state):\n"
                '    if state.timeframes["5m"].close > bar.close:\n'
                "        pass\n"
            ),
        },
        {"algorithm": "__import__('os')"},
        {
            "parameters": {
                "opening_time": "17:30",
                "max_positions": 1,
                "max_daily_losses": 1,
                "max_daily_wins": 1,
            }
        },
        {
            "parameters": {
                "channel_points": "NaN",
                "max_positions": 1,
                "max_daily_losses": 1,
                "max_daily_wins": 1,
            }
        },
        {
            "parameters": {
                "consecutive_bars": 0,
                "max_positions": 1,
                "max_daily_losses": 1,
                "max_daily_wins": 1,
            }
        },
        {"unexpected": True},
    ],
)
def test_invalid_setups_are_rejected_without_persistence(tmp_path, setup_data, changes):
    setup_data.update(changes)
    with client_for(tmp_path / "setups.sqlite3") as client:
        login(client)
        assert client.post("/api/setups", json=setup_data).status_code == 422
        assert client.get("/api/setups").json() == []


def test_remote_and_cross_origin_requests_are_rejected(tmp_path, setup_data):
    app = create_app(tmp_path / "setups.sqlite3")
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("192.0.2.1", 50000)) as client:
        assert client.get("/api/algorithms").status_code == 403
    with client_for(tmp_path / "setups.sqlite3") as client:
        login(client)
        assert (
            client.get("/api/algorithms", headers={"Host": "attacker.example"}).status_code == 403
        )
        assert (
            client.post(
                "/api/setups", json=setup_data, headers={"Origin": "https://attacker.example"}
            ).status_code
            == 403
        )
        assert client.post("/api/setups", content="{}").status_code == 415
        assert "frame-ancestors 'none'" in client.get("/").headers["content-security-policy"]
        assert client.get("/api/setups").json() == []


def test_login_is_required_and_logout_invalidates_session(tmp_path):
    with client_for(tmp_path / "setups.sqlite3") as client:
        assert client.get("/api/algorithms").status_code == 401
        assert client.post("/api/runs").status_code == 401
        assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
        excessive = "private-test-input" * 100
        invalid = client.post("/api/auth/login", json={"password": excessive})
        assert invalid.status_code == 422
        assert excessive not in invalid.text
        response = client.post("/api/auth/login", json={"password": TEST_PASSWORD})
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie
        assert client.get("/api/auth/session").status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/setups").status_code == 401


def test_missing_or_short_password_prevents_startup(tmp_path, monkeypatch):
    monkeypatch.delenv("BACKTEST_APP_PASSWORD")
    with pytest.raises(ValueError, match="BACKTEST_APP_PASSWORD"):
        with client_for(tmp_path / "setups.sqlite3"):
            pass


def test_repeated_bad_passwords_are_rate_limited(tmp_path):
    with client_for(tmp_path / "setups.sqlite3") as client:
        for _ in range(8):
            assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
        assert client.post("/api/auth/login", json={"password": TEST_PASSWORD}).status_code == 429


def test_sessions_expire_and_logout_invalidates_tokens(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: 0.0)
    monkeypatch.setattr("api.auth.time", clock)
    auth = LocalAuth(TEST_PASSWORD)
    token = auth.login(TEST_PASSWORD)
    assert token is not None and auth.authenticated(token)
    clock.monotonic = lambda: SESSION_SECONDS
    assert not auth.authenticated(token)
    token = auth.login(TEST_PASSWORD)
    assert token is not None
    auth.logout(token)
    assert not auth.authenticated(token)


def test_different_algorithms_and_markets_have_independent_validation(tmp_path, setup_data):
    setup_data.update(
        algorithm="simple-moving-average",
        broker="Another Broker",
        trading_pair="BTCUSD",
        parameters={"fast_window": 5, "slow_window": 20, "volume": "2"},
    )
    with client_for(tmp_path / "setups.sqlite3") as client:
        login(client)
        saved = client.post("/api/setups", json=setup_data)
        assert saved.status_code == 201
        assert saved.json()["setup"]["broker"] == "Another Broker"
        assert saved.json()["setup"]["parameters"]["fast_window"] == 5
        setup_data["parameters"]["fast_window"] = 20
        assert client.post("/api/setups", json=setup_data).status_code == 422


def test_daily_open_comparison_setups_are_validated(tmp_path, setup_data):
    setup_data.update(
        algorithm="daily-open-comparison",
        trading_pair="WDO$N",
        bar_minutes=4,
        initial_balance="0",
        allow_negative_balance=True,
        parameters={"entry_time": "09:30", "hard_close_time": "17:28", "volume": "1"},
    )
    with client_for(tmp_path / "setups.sqlite3") as client:
        login(client)
        response = client.post("/api/setups", json=setup_data)
        assert response.status_code == 201
        assert response.json()["setup"]["initial_balance"] == "0"
        assert response.json()["setup"]["allow_negative_balance"] is True
        assert response.json()["setup"]["parameters"]["hard_close_time"] == "17:28:00"
        setup_data["parameters"]["hard_close_time"] = "09:00"
        assert client.post("/api/setups", json=setup_data).status_code == 422
        setup_data["parameters"]["hard_close_time"] = "17:28"
        setup_data["parameters"]["volume"] = 0
        assert client.post("/api/setups", json=setup_data).status_code == 422
        setup_data["parameters"]["volume"] = 1
        setup_data["parameters"]["entry_time"] = "09:30:00-03:00"
        assert client.post("/api/setups", json=setup_data).status_code == 422
        setup_data["parameters"]["entry_time"] = "09:30"
        setup_data["initial_balance"] = "-1"
        assert client.post("/api/setups", json=setup_data).status_code == 422
        assert len(client.get("/api/setups").json()) == 1
        assert client.post("/api/runs", json={"setup_id": response.json()["id"]}).status_code == 422


def test_optimization_drafts_validate_ranges_and_persist(tmp_path, setup_data):
    path = tmp_path / "setups.sqlite3"
    setup_data.update(
        algorithm="simple-moving-average",
        parameters={"fast_window": 5, "slow_window": 20, "volume": "1"},
    )
    with client_for(path) as client:
        assert client.get("/api/optimizations").status_code == 401
        login(client)
        setup = client.post("/api/setups", json=setup_data).json()
        draft = {
            "name": "WIN genetic",
            "setup_id": setup["id"],
            "population": 20,
            "generations": 50,
            "seed": 42,
            "ranges": {
                "fast_window": {"start": "2", "end": "10", "step": "2"},
                "slow_window": {"start": "20", "end": "30", "step": "5"},
                "volume": {"start": "0.5", "end": "2", "step": "0.5"},
            },
        }
        assert client.post("/api/optimizations", content="{}").status_code == 415
        assert (
            client.post(
                "/api/optimizations", json=draft, headers={"Origin": "https://attacker.example"}
            ).status_code
            == 403
        )
        saved = client.post("/api/optimizations", json=draft)
        assert saved.status_code == 201
        saved = saved.json()
        assert saved["status"] == "draft"
        assert saved["draft"]["fitness"] == "recovery_factor"
        assert saved["draft"]["method"] == "fast_genetic"
        assert saved["draft"]["interruption_policy"] == "resume"
        assert saved["draft"]["ranges"] == draft["ranges"]
        invalid_ranges = [
            {"fast_window": {"start": "2", "end": "9", "step": "2"}},
            {"fast_window": {"start": "2", "end": "10", "step": "0"}},
            {"fast_window": {"start": "2.5", "end": "3.5", "step": "1"}},
            {"fast_window": {"start": "10", "end": "2", "step": "2"}},
            {"fast_window": {"start": "2", "end": "20", "step": "2"}},
            {"volume": {"start": "0", "end": "2", "step": "1"}},
            {"volume": {"start": "NaN", "end": "2", "step": "1"}},
            {"unknown": {"start": "1", "end": "2", "step": "1"}},
            {},
        ]
        for ranges in invalid_ranges:
            response = client.post("/api/optimizations", json={**draft, "ranges": ranges})
            assert response.status_code == 422, (ranges, response.text)
        assert (
            client.post("/api/optimizations", json={**draft, "setup_id": str(uuid4())}).status_code
            == 404
        )
        assert client.post("/api/optimization-runs").status_code == 503
        assert client.get("/api/optimizations").json() == [saved]
        decimal_draft = {
            **draft,
            "name": "Decimal range",
            "ranges": {"volume": {"start": "0.1", "end": "0.3", "step": "0.1"}},
        }
        assert client.post("/api/optimizations", json=decimal_draft).status_code == 201
    with client_for(path) as client:
        login(client)
        persisted = client.get("/api/optimizations").json()
        assert len(persisted) == 2 and persisted[1] == saved


def test_linear_rule_drafts_persist_replace_and_validate(tmp_path):
    path = tmp_path / "setups.sqlite3"
    rules = {
        "broker": "XP",
        "trading_pair": "WDO$N",
        "currency": "BRL",
        "tick_size": "0.5",
        "tick_value": "5",
        "margin_per_contract": "155",
        "round_trip_fee_per_contract": "2.50",
        "allows_limit_orders": False,
        "daily_withholding_percent": "1",
        "monthly_tax_percent": "20",
        "carry_monthly_losses": True,
        "carry_unused_withholding": True,
        "tax_settlement": "local_period_end",
        "partial_month_settlement": "pending",
        "tax_rounding": "half_up",
        "currency_places": 2,
    }
    with client_for(path) as client:
        assert client.get("/api/trading-rules").status_code == 401
        assert client.post("/api/trading-rules", json=rules).status_code == 401
        login(client)
        assert client.post("/api/trading-rules", content="{}").status_code == 415
        assert (
            client.post(
                "/api/trading-rules", json=rules, headers={"Origin": "https://attacker.example"}
            ).status_code
            == 403
        )
        created = client.post("/api/trading-rules", json=rules).json()
        assert created["rules"] == rules
        for changes in (
            {"tick_size": "0"},
            {"tick_value": "NaN"},
            {"monthly_tax_percent": "101"},
            {"round_trip_fee_per_contract": "-1"},
            {"carry_unused_withholding": "true"},
            {"allows_limit_orders": "false"},
            {"tax_rounding": "floor"},
            {"currency_places": True},
        ):
            assert client.post("/api/trading-rules", json={**rules, **changes}).status_code == 422
        assert client.get("/api/trading-rules").json() == [created]
    with client_for(path) as client:
        login(client)
        assert client.get("/api/trading-rules").json() == [created]
        rules["round_trip_fee_per_contract"] = "3.00"
        replaced = client.post("/api/trading-rules", json=rules).json()
        assert replaced["id"] == created["id"]
        assert replaced["created_at"] == created["created_at"]
        assert replaced["rules"] == rules
        assert client.get("/api/trading-rules").json() == [replaced]
        legacy = {
            key: value
            for key, value in rules.items()
            if key
            not in {"tax_settlement", "partial_month_settlement", "tax_rounding", "currency_places"}
        }
        legacy["trading_pair"] = "OLD"
        assert client.post("/api/trading-rules", json=legacy).json()["rules"] == legacy


def test_upload_requires_auth_valid_parquet_and_existing_reference(
    tmp_path, setup_data, monkeypatch
):
    path = tmp_path / "setups.sqlite3"
    with client_for(path) as client:
        assert client.post("/api/uploads", content=b"data").status_code == 401
        login(client)
        assert (
            client.post(
                "/api/uploads",
                content=b"not parquet",
                headers={"Content-Type": "application/octet-stream"},
            ).status_code
            == 422
        )
        output = io.BytesIO()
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
            output,
        )
        payload = output.getvalue()
        response = client.post(
            "/api/uploads", content=payload, headers={"Content-Type": "application/octet-stream"}
        )
        assert response.status_code == 201
        identifier = response.json()["upload_id"]
        if os.name == "posix":
            upload_path = tmp_path / "setups_uploads" / (identifier + ".parquet")
            assert stat.S_IMODE(upload_path.stat().st_mode) & 0o077 == 0
        setup_data["source"] = {"kind": "upload", "upload_id": identifier}
        assert client.post("/api/setups", json=setup_data).status_code == 201
        setup_data["timestamp_column"] = "missing"
        assert client.post("/api/setups", json=setup_data).status_code == 422
        setup_data["timestamp_column"] = "DateTime_UTC"
        setup_data["source"]["upload_id"] = "0" * 32
        assert client.post("/api/setups", json=setup_data).status_code == 422
        monkeypatch.setattr("api.uploads.MAX_UPLOAD_BYTES", 10)
        assert (
            client.post(
                "/api/uploads",
                content=payload,
                headers={"Content-Type": "application/octet-stream"},
            ).status_code
            == 413
        )
        assert len(list((tmp_path / "setups_uploads").iterdir())) == 1


def test_causal_run_is_persisted_with_setup_rules_tax_and_equity(tmp_path, setup_data):
    database = tmp_path / "setups.sqlite3"
    rules = {
        "broker": "XP",
        "trading_pair": "WIN",
        "currency": "BRL",
        "tick_size": "5",
        "tick_value": "1",
        "margin_per_contract": "155",
        "round_trip_fee_per_contract": "0.50",
        "daily_withholding_percent": "1",
        "monthly_tax_percent": "20",
        "carry_monthly_losses": True,
        "carry_unused_withholding": True,
        "tax_settlement": "local_period_end",
        "partial_month_settlement": "pending",
        "tax_rounding": "half_up",
        "currency_places": 2,
    }
    buffer = io.BytesIO()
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
        buffer,
    )
    with client_for(database) as client:
        login(client)
        upload = client.post(
            "/api/uploads",
            content=buffer.getvalue(),
            headers={"Content-Type": "application/octet-stream"},
        )
        setup_data.update(
            algorithm="one-bar-momentum",
            trading_pair="WIN",
            parameters={"volume": "1"},
            source={"kind": "upload", "upload_id": upload.json()["upload_id"]},
            bar_minutes=1,
            timezone="UTC",
            start_date="2025-01-31",
            end_date="2025-01-31",
            initial_balance="0",
            allow_negative_balance=True,
        )
        setup_id = client.post("/api/setups", json=setup_data).json()["id"]
        assert client.post("/api/runs", json={"setup_id": setup_id}).status_code == 422
        incomplete = {
            key: value
            for key, value in rules.items()
            if key
            not in {"tax_settlement", "partial_month_settlement", "tax_rounding", "currency_places"}
        }
        assert client.post("/api/trading-rules", json=incomplete).status_code == 200
        assert client.post("/api/runs", json={"setup_id": setup_id}).status_code == 422
        assert client.post("/api/trading-rules", json=rules).status_code == 200
        response = client.post("/api/runs", json={"setup_id": setup_id})
        assert response.status_code == 202
        identifier = response.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            record = client.get("/api/runs/" + identifier).json()
            if record["status"] not in ("queued", "running"):
                break
            time.sleep(0.01)
        assert record["status"] == "completed", record
        result = record["result"]
        assert result["payoff"] == "2.80"
        assert result["setup"]["algorithm_version"] == 1
        assert len(result["algorithm_source_sha256"]) == 64
        assert result["trades"][0]["entry_price"] == "120"
        assert result["trades"][0]["exit_price"] == "140"
        assert result["balance_history"][-1]["equity"] == "2.80"
        assert result["tax_settlements"][0]["withholding"] == "0.04"
        assert result["tax_settlements"][1]["cash_due"] == "0.66"
        assert len(result["source_sha256"]) == 64
        assert result["order_history"][-1]["status"] == "pending"
        setup_data.update(
            name="Hedging execution",
            position_mode="HEDGING",
            algorithm_source=(
                "def on_bar(bar, state):\n"
                "    if bar.close == 110:\n"
                "        createPosition(size=1, direction=LONG)\n"
                "        createPosition(size=1, direction=SHORT)\n"
            ),
        )
        hedge_setup = client.post("/api/setups", json=setup_data)
        assert hedge_setup.status_code == 201
        hedge_run = client.post("/api/runs", json={"setup_id": hedge_setup.json()["id"]})
        assert hedge_run.status_code == 202
        hedge_id = hedge_run.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            hedge_record = client.get("/api/runs/" + hedge_id).json()
            if hedge_record["status"] not in ("queued", "running"):
                break
            time.sleep(0.01)
        assert hedge_record["status"] == "completed", hedge_record
        assert hedge_record["result"]["open_position"] is None
        assert {p["side"] for p in hedge_record["result"]["open_positions"]} == {1, -1}
    with client_for(database) as client:
        login(client)
        assert client.get("/api/runs/" + identifier).json() == record
        assert identifier in {run["id"] for run in client.get("/api/runs").json()["runs"]}


def test_run_rejects_private_data_url_and_reports_failure(tmp_path, setup_data):
    with client_for(tmp_path / "db.sqlite3") as client:
        login(client)
        rules = {
            "broker": "XP",
            "trading_pair": "WIN",
            "currency": "BRL",
            "tick_size": "5",
            "tick_value": "1",
            "margin_per_contract": "155",
            "round_trip_fee_per_contract": "0.5",
            "daily_withholding_percent": "1",
            "monthly_tax_percent": "20",
            "carry_monthly_losses": True,
            "carry_unused_withholding": True,
            "tax_settlement": "local_period_end",
            "partial_month_settlement": "pending",
            "tax_rounding": "half_up",
            "currency_places": 2,
        }
        client.post("/api/trading-rules", json=rules)
        setup_data.update(
            algorithm="one-bar-momentum",
            trading_pair="WIN",
            parameters={},
            source={"kind": "url", "url": "https://127.0.0.1/data"},
        )
        setup_id = client.post("/api/setups", json=setup_data).json()["id"]
        run_id = client.post("/api/runs", json={"setup_id": setup_id}).json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            record = client.get("/api/runs/" + run_id).json()
            if record["status"] == "failed":
                break
            time.sleep(0.01)
        assert record["status"] == "failed"
        assert "public addresses" in record["error"]
        assert record["result"] is None


def test_active_runner_locks_database_and_stale_jobs_are_interrupted(tmp_path):
    database = tmp_path / "db.sqlite3"
    with client_for(database):
        with pytest.raises(RuntimeError, match="Another workspace"):
            with client_for(database):
                pass
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspace_runs (id, created_at, updated_at, status, setup_json, rules_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (str(uuid4()), "2025-01-01", "2025-01-01", "running", "{}", "{}"),
        )
    with client_for(database) as client:
        login(client)
        run = client.get("/api/runs").json()["runs"][0]
        assert run["status"] == "interrupted"
        assert "start a new run" in run["error"]


def test_workspace_runs_are_paginated(tmp_path):
    database = tmp_path / "db.sqlite3"
    with client_for(database) as client:
        login(client)
        with sqlite3.connect(database) as connection:
            for index in range(3):
                connection.execute(
                    "INSERT INTO workspace_runs (id, created_at, updated_at, status, setup_json, rules_json) "
                    "VALUES (?, ?, ?, 'completed', '{}', '{}')",
                    (str(uuid4()), "2025-01-0{}".format(index + 1), "2025-01-01"),
                )
        first = client.get("/api/runs?limit=2").json()
        second = client.get("/api/runs?limit=2&offset=2").json()
        assert len(first["runs"]) == 2 and first["has_more"]
        assert len(second["runs"]) == 1 and not second["has_more"]
        assert client.get("/api/runs?limit=0").status_code == 422


def test_existing_results_are_browsable_without_modifying_database(tmp_path):
    database = tmp_path / "results.sqlite3"
    identifier = uuid4()
    result = {"id": str(identifier), "metrics": {"trades": 2}}
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE simulation_results (id TEXT, completed_at TEXT, payoff TEXT, metrics_json TEXT, result_json TEXT)"
        )
        connection.execute(
            "INSERT INTO simulation_results VALUES (?, ?, ?, ?, ?)",
            (str(identifier), "2025-01-01", "5", json.dumps(result["metrics"]), json.dumps(result)),
        )
    with client_for(tmp_path / "setups.sqlite3") as client:
        login(client)
        response = client.get("/api/results")
        assert response.status_code == 200
        assert response.json()["results"][0]["id"] == str(identifier)
        assert client.get("/api/results/" + str(identifier)).json() == result
        assert client.get("/api/results/" + str(uuid4())).status_code == 404
        assert client.get("/api/results?limit=101").status_code == 422


def test_existing_legacy_drafts_are_preserved(tmp_path):
    database = tmp_path / "setups.sqlite3"
    legacy = {"name": "Previous setup", "source_url": "https://example.com/data.parquet"}
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE backtest_setups (id TEXT PRIMARY KEY, created_at TEXT, setup_json TEXT)"
        )
        connection.execute(
            "INSERT INTO backtest_setups VALUES (?, ?, ?)",
            (str(uuid4()), "2025-01-01", json.dumps(legacy)),
        )
    existing_mode = stat.S_IMODE(database.stat().st_mode)
    with client_for(database) as client:
        login(client)
        assert client.get("/api/setups").json()[0]["setup"] == legacy
    assert stat.S_IMODE(database.stat().st_mode) == existing_mode
