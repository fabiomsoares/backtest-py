"""Local setup API tests."""

import pytest

pytest.importorskip("fastapi", reason="Install the api extra to run API tests")
pytest.importorskip("httpx", reason="Install the test-api extra to run API tests")

from fastapi.testclient import TestClient

from api.app import create_app


@pytest.fixture
def setup_data():
    return {
        "name": "WIN test",
        "source_url": "https://example.com/WIN$NM15.parquet",
        "start_date": "2025-01-01",
        "end_date": "2025-02-01",
        "opening_time": "09:30",
        "closing_time": "17:00",
        "hard_close_time": "17:30",
        "consecutive_bars": 2,
        "entry_offset": "5",
        "channel_points": "200",
        "risk_reward": "2",
        "volume": "1",
        "max_positions": 1,
        "max_daily_losses": 2,
        "max_daily_wins": 3,
    }


def client_for(path):
    return TestClient(
        create_app(path), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)
    )


def test_setup_persists_across_application_restarts(tmp_path, setup_data):
    path = tmp_path / "setups.sqlite3"
    with client_for(path) as client:
        catalog = client.get("/api/algorithms").json()
        assert catalog[0]["id"] == "consecutive-limit"
        assert catalog[0]["status"] == "planned"
        response = client.post("/api/setups", json=setup_data)
        assert response.status_code == 201
        saved = response.json()
        assert saved["setup"]["source_url"] == setup_data["source_url"]
        assert saved["setup"]["bar_minutes"] == 15
    with client_for(path) as client:
        assert client.get("/api/setups").json() == [saved]
        response = client.post("/api/runs")
        assert response.status_code == 503
        assert "unavailable" in response.json()["detail"]


@pytest.mark.parametrize(
    "changes",
    [
        {"source_url": "http://example.com/file"},
        {"source_url": "https://user:password@example.com/file"},
        {"source_url": "https://example.com/file#fragment"},
        {"start_date": "2025-03-01"},
        {"opening_time": "17:30"},
        {"closing_time": "18:00"},
        {"hard_close_time": "17:30+01:00"},
        {"channel_points": "NaN"},
        {"consecutive_bars": 0},
        {"unexpected": True},
    ],
)
def test_invalid_setups_are_rejected_without_persistence(tmp_path, setup_data, changes):
    setup_data.update(changes)
    with client_for(tmp_path / "setups.sqlite3") as client:
        assert client.post("/api/setups", json=setup_data).status_code == 422
        assert client.get("/api/setups").json() == []


def test_remote_and_cross_origin_requests_are_rejected(tmp_path, setup_data):
    app = create_app(tmp_path / "setups.sqlite3")
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("192.0.2.1", 50000)) as client:
        assert client.get("/api/algorithms").status_code == 403
    with client_for(tmp_path / "setups.sqlite3") as client:
        assert client.get("/api/algorithms", headers={"Host": "attacker.example"}).status_code == 403
        assert client.post(
            "/api/setups", json=setup_data, headers={"Origin": "https://attacker.example"}
        ).status_code == 403
        assert client.post("/api/setups", content="{}").status_code == 415
        assert "frame-ancestors 'none'" in client.get("/").headers["content-security-policy"]
        assert client.get("/api/setups").json() == []
