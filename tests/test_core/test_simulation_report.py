"""Standalone reports retain all saved rows without loading external resources."""

import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from backtest.visualization.reports import generate_simulation_html_report


class ReportParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.payload = ""
        self.in_payload = False
        self.remote_resources = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("id") == "report-data":
            self.in_payload = True
        if tag in ("script", "link", "img", "iframe"):
            self.remote_resources.extend(attrs[key] for key in ("src", "href") if key in attrs)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_payload = False

    def handle_data(self, data):
        if self.in_payload:
            self.payload += data


@pytest.fixture
def payload():
    return {
        "id": "test-result",
        "run": {"id": "test-run", "label": "Test run", "bindings": []},
        "completed_at": "2025-01-01T10:00:00",
        "metrics": {"payoff": "12.34567890123456789", "trades": 151},
        "trades": [
            {"position_id": str(index), "net_pnl": str(index), "reason": "signal"}
            for index in range(151)
        ],
        "order_history": [{"status": "CANCELLED", "reason": "expired"}],
        "balance_history": [{"timestamp": "2025-01-01", "equity": "1000", "cash": "1000"}],
        "position_history": [{"status": "OPEN", "position_id": "0"}],
    }


def test_report_embeds_every_record_and_escapes_untrusted_labels(tmp_path, payload):
    hostile = '</script><img src="https://invalid.example/" onerror="alert(1)"> & <test>'
    payload["run"]["label"] = hostile
    payload["trades"][-1]["reason"] = hostile
    path = generate_simulation_html_report(payload, tmp_path / "nested" / "report.html")
    parser = ReportParser()
    document = path.read_text()
    parser.feed(document)
    restored = json.loads(parser.payload)
    assert restored == payload
    assert len(restored["trades"]) == 151
    assert restored["trades"][-1]["reason"] == hostile
    assert not parser.remote_resources
    assert hostile not in document
    assert r"\u003c/script\u003e" in parser.payload


def test_report_handles_older_saved_shape_without_fabricating_history(tmp_path, payload):
    del payload["position_history"]
    path = generate_simulation_html_report(payload, tmp_path / "older.html")
    parser = ReportParser()
    document = path.read_text()
    parser.feed(document)
    assert "position_history" not in json.loads(parser.payload)
    assert "missing position history" in document
    with pytest.raises(ValueError, match="missing fields"):
        generate_simulation_html_report({}, tmp_path / "invalid.html")


def test_export_cli_selects_results_without_modifying_database(tmp_path, payload):
    database = tmp_path / "results.sqlite3"
    with sqlite3.connect(str(database)) as connection:
        connection.execute(
            "CREATE TABLE simulation_results (id TEXT, completed_at TEXT, result_json TEXT)"
        )
        connection.execute(
            "INSERT INTO simulation_results VALUES (?, ?, ?)",
            (payload["id"], "2025-01-01", json.dumps(payload)),
        )
        newer = {**payload, "id": "new-result"}
        connection.execute(
            "INSERT INTO simulation_results VALUES (?, ?, ?)",
            (newer["id"], "2025-01-02", json.dumps(newer)),
        )
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    root = Path(__file__).resolve().parents[2]
    command = [sys.executable, str(root / "scripts/export_simulation_report.py"), str(database)]
    subprocess.run(command, cwd=root, check=True, capture_output=True, timeout=30)
    parser = ReportParser()
    parser.feed(database.with_suffix(".html").read_text())
    assert json.loads(parser.payload)["id"] == "new-result"
    selected = tmp_path / "selected.html"
    subprocess.run(
        command + ["--result-id", payload["id"], "--output", str(selected)],
        cwd=root,
        check=True,
        capture_output=True,
        timeout=30,
    )
    parser = ReportParser()
    parser.feed(selected.read_text())
    assert json.loads(parser.payload)["id"] == payload["id"]
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
