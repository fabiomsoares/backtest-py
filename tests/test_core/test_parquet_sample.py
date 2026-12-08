"""Verify that smoke-test input is bounded before pandas materialization."""

import json
from decimal import Decimal
from pathlib import Path
import sqlite3
import subprocess
import sys

import pandas as pd
import pyarrow.parquet as pq
import pytest

from backtest.data.parquet import load_parquet_bars
from backtest.models.market_data import TimeFrame, TimeUnit


@pytest.mark.parametrize("datetime_index", [False, True])
def test_sample_stops_reading_batches_at_requested_limit(tmp_path, monkeypatch, datetime_index):
    frame = pd.DataFrame(
        {
            "datetime": pd.date_range("2025-01-01", periods=20, freq="min"),
            "open": [100] * 20,
            "high": [102] * 20,
            "low": [98] * 20,
            "close": [101] * 20,
            "volume": [1] * 20,
        }
    )
    if datetime_index:
        frame = frame.set_index("datetime")
    path = tmp_path / "sample.parquet"
    frame.to_parquet(path, row_group_size=4)
    original = pq.ParquetFile.iter_batches
    yielded_rows = []

    def bounded_batches(self, *args, **kwargs):
        for batch in original(self, *args, **kwargs):
            yielded_rows.append(batch.num_rows)
            yield batch
            raise AssertionError("reader requested a batch after reaching max_bars")

    monkeypatch.setattr(pq.ParquetFile, "iter_batches", bounded_batches)
    bars = load_parquet_bars(str(path), "WIN$NBRL", max_bars=3)
    assert len(bars) == 3
    assert yielded_rows == [3]
    expected_timestamp = frame.index[2] if datetime_index else frame["datetime"].iloc[2]
    assert bars[-1].timestamp == expected_timestamp


def test_parquet_rejects_nonpositive_limits_and_nonchronological_data(tmp_path):
    with pytest.raises(ValueError, match="max_bars"):
        load_parquet_bars("unused.parquet", "WIN$NBRL", max_bars=0)
    path = tmp_path / "out_of_order.parquet"
    pd.DataFrame(
        {"open": [100, 100], "high": [100, 100], "low": [100, 100], "close": [100, 100]},
        index=pd.to_datetime(["2025-01-02", "2025-01-01"]),
    ).to_parquet(path)
    with pytest.raises(ValueError, match="strictly increasing"):
        load_parquet_bars(str(path), "WIN$NBRL", max_bars=2)


def test_parquet_selects_utc_timestamp_and_explicit_m15_timeframe(tmp_path):
    path = tmp_path / "win_m15.parquet"
    pd.DataFrame(
        {
            "DateTime": pd.to_datetime(["2025-01-02 09:30", "2025-01-02 09:45"]),
            "DateTime_UTC": pd.to_datetime(
                ["2025-01-02 12:30Z", "2025-01-02 12:45Z"], utc=True
            ),
            "Open": [100, 101],
            "High": [102, 103],
            "Low": [99, 100],
            "Close": [101, 102],
        }
    ).to_parquet(path)
    timeframe = TimeFrame(TimeUnit.MINUTE, 15)

    bars = load_parquet_bars(
        str(path), "WIN$NBRL", timeframe=timeframe, timestamp_column="DateTime_UTC"
    )

    assert bars[0].timestamp == pd.Timestamp("2025-01-02 12:30Z")
    assert bars[1].timestamp == pd.Timestamp("2025-01-02 12:45Z")
    assert all(bar.timeframe == timeframe for bar in bars)
    with pytest.raises(ValueError, match="timestamp column"):
        load_parquet_bars(str(path), "WIN$NBRL", timestamp_column="missing")


def test_win_cli_defaults_to_1000_bars_and_saves_limit_settings(tmp_path):
    path = tmp_path / "WIN.parquet"
    database = tmp_path / "results.sqlite3"
    pd.DataFrame(
        {"open": [100] * 1005, "high": [100] * 1005, "low": [100] * 1005, "close": [100] * 1005},
        index=pd.date_range("2025-01-01", periods=1005, freq="min"),
    ).to_parquet(path, row_group_size=100)
    root = Path(__file__).resolve().parents[2]
    subprocess.run(
        [
            sys.executable,
            str(root / "examples/win_sma_simulation.py"),
            str(path),
            "--strategy",
            "two-candle-limit",
            "--database",
            str(database),
            "--entry-offset",
            "5",
            "--stop-loss-points",
            "10",
            "--take-profit-points",
            "20",
            "--expire-after-bars",
            "2",
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    with sqlite3.connect(str(database)) as connection:
        row = connection.execute("SELECT result_json FROM simulation_results").fetchone()
    result = json.loads(row[0])
    assert result["context"]["market_data"][0]["bars"] == 1000
    assert len(result["balance_history"]) == 1000
    settings = result["run"]["bindings"][0]["parameters"]
    assert settings["expire_after_bars"] == 2
    assert Decimal(settings["take_profit_points"]) == Decimal("20")
    assert database.with_suffix(".html").is_file()
    assert "position_history" in result


def test_win_cli_accepts_utc_timestamps_and_m15_bars(tmp_path):
    path = tmp_path / "WIN.parquet"
    database = tmp_path / "results.sqlite3"
    pd.DataFrame(
        {
            "DateTime": pd.date_range("2025-01-02 09:30", periods=2, freq="15min"),
            "DateTime_UTC": pd.date_range(
                "2025-01-02 12:30", periods=2, freq="15min", tz="UTC"
            ),
            "open": [100, 100],
            "high": [100, 100],
            "low": [100, 100],
            "close": [100, 100],
        }
    ).to_parquet(path)
    root = Path(__file__).resolve().parents[2]
    subprocess.run(
        [
            sys.executable,
            str(root / "examples/win_sma_simulation.py"),
            str(path),
            "--bar-minutes",
            "15",
            "--timestamp-column",
            "DateTime_UTC",
            "--database",
            str(database),
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    with sqlite3.connect(str(database)) as connection:
        result = json.loads(connection.execute("SELECT result_json FROM simulation_results").fetchone()[0])
    market_data = result["context"]["market_data"][0]
    assert market_data["start"] == "2025-01-02T12:30:00+00:00"
    assert market_data["timeframes"] == [
        {"unit": "MINUTE", "multiplier": 15, "offset": 0, "code": "15m"}
    ]
