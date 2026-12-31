import importlib.util
import json
from datetime import timedelta
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest
import pandas as pd


@pytest.fixture
def cell_source():
    path = Path(__file__).resolve().parents[1] / "examples" / "win_range_position_parity.ipynb"
    notebook = json.loads(path.read_text(encoding="utf-8"))

    def source(marker):
        return next(
            "".join(cell["source"])
            for cell in notebook["cells"]
            if cell["cell_type"] == "code" and marker in "".join(cell["source"])
        )

    return source


def test_colab_bootstrap_installs_without_a_checkout(cell_source, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: object() if name in ("google", "google.colab", "plotly") else find_spec(name),
    )
    calls = []
    monkeypatch.setattr(subprocess, "check_call", calls.append)
    namespace = {}
    exec(cell_source("GIT_REF ="), namespace)
    assert namespace["IN_COLAB"]
    assert namespace["ROOT"] == tmp_path
    assert len(calls) == 2
    assert calls[0][:4] == [sys.executable, "-m", "pip", "install"]
    assert calls[0][-1].endswith("backtest-py.git@development-refactor")
    assert calls[1][-1] == calls[0][-1]
    assert {"--force-reinstall", "--no-deps", "--no-cache-dir"}.issubset(calls[1])


def test_closing_prints_are_removed_from_signal_history(cell_source):
    source = cell_source("def drop_closing_prints")
    namespace = {}
    exec(source[source.index("def drop_closing_prints") : source.index("\n# Each extra")], namespace)
    # 21:30 UTC is 18:30 in Sao Paulo; only the flat bar at that time is a closing print.
    index = pd.DatetimeIndex(
        ["2026-12-14 21:15", "2026-12-14 21:30", "2026-12-15 21:30", "2026-12-16 12:00"], tz="UTC"
    )
    bars = pd.DataFrame({"high": [5, 5, 6, 5], "low": [5, 5, 4, 5]}, index=index)
    kept = namespace["drop_closing_prints"](bars, "America/Sao_Paulo")
    assert list(kept.index) == [index[0], index[2], index[3]]


def test_both_touched_flags_only_stops_whose_exit_bar_reached_the_target(cell_source):
    source = cell_source("def m15_trade_table")
    namespace = {"pd": pd}
    exec(source[source.index("def m15_trade_table") : source.index("def performance")], namespace)
    index = pd.date_range("2026-01-05 12:00", periods=3, freq="15min", tz="UTC")
    # Long stop/target at 700/1200 and short stop/target at 1300/800 around an entry of 1000.
    bars = pd.DataFrame({"high": [1200, 1100, 1300], "low": [700, 700, 800]}, index=index)
    trades = [
        {"opened_at": start, "timestamp": start + pd.Timedelta(minutes=15), "side": side,
         "entry_price": "1000", "net_pnl": "-60", "reason": "stop_loss"}
        for start, side in ((index[0], 1), (index[1], 1), (index[2], -1))
    ]
    settings = SimpleNamespace(stop_points=300, take_points=200, point_size=1)
    table = namespace["m15_trade_table"](trades, bars, settings, "America/Sao_Paulo")
    assert table.both_touched.tolist() == [True, False, True]


def test_local_bootstrap_uses_checkout_without_installing(cell_source, monkeypatch, tmp_path):
    (tmp_path / "backtest").mkdir()
    examples = tmp_path / "examples"
    examples.mkdir()
    monkeypatch.chdir(examples)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(subprocess, "check_call", lambda args: pytest.fail("local pip install"))
    monkeypatch.setattr(sys, "path", list(sys.path))
    namespace = {}
    exec(cell_source("GIT_REF ="), namespace)
    assert not namespace["IN_COLAB"]
    assert namespace["ROOT"] == tmp_path
    assert sys.path[0] == str(tmp_path)


def test_import_cell_rejects_an_already_loaded_old_coverage_api(cell_source, monkeypatch, tmp_path):
    from backtest.validation import range_position

    def old_coverage_days(m1, m15, start, end, tz):
        return pd.DataFrame()

    monkeypatch.setattr(range_position, "coverage_days", old_coverage_days)
    namespace = {"ROOT": tmp_path, "IN_COLAB": True}
    with pytest.raises(RuntimeError, match="Restart session"):
        exec(cell_source("INPUT_DIR ="), namespace)
    assert "INPUT_DIR" not in namespace


def install_uploader(monkeypatch, upload):
    google = ModuleType("google")
    colab = ModuleType("google.colab")
    colab.files = SimpleNamespace(upload=upload)
    google.colab = colab
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)


def input_state(tmp_path, colab=True):
    return {
        "Path": Path,
        "ROOT": tmp_path,
        "IN_COLAB": colab,
        "LOG_PATH": tmp_path / "20261230.log",
        "SET_PATH": tmp_path / "rangepositioneav130_c1.set",
    }


def test_colab_upload_accepts_renamed_inputs_and_reuses_them(cell_source, monkeypatch, tmp_path):
    def upload():
        for name in ("tester (1).log", "strategy.SET"):
            (tmp_path / name).write_text("reference", encoding="utf-8")
        return {"tester (1).log": b"reference", "strategy.SET": b"reference"}

    install_uploader(monkeypatch, upload)
    namespace = input_state(tmp_path)
    source = cell_source("if IN_COLAB and")
    exec(source, namespace)
    assert namespace["LOG_PATH"] == tmp_path / "tester (1).log"
    assert namespace["SET_PATH"] == tmp_path / "strategy.SET"
    install_uploader(monkeypatch, lambda: pytest.fail("repeated upload"))
    exec(source, namespace)


def test_missing_or_ambiguous_upload_is_explicit(cell_source, monkeypatch, tmp_path):
    source = cell_source("if IN_COLAB and")
    install_uploader(monkeypatch, lambda: {})
    with pytest.raises(ValueError, match="exactly one .log"):
        exec(source, input_state(tmp_path))
    install_uploader(monkeypatch, lambda: {"one.log": b"", "two.log": b"", "strategy.set": b""})
    with pytest.raises(ValueError, match="exactly one .log"):
        exec(source, input_state(tmp_path))
    with pytest.raises(FileNotFoundError, match="Set LOG_PATH/SET_PATH"):
        exec(source, input_state(tmp_path, colab=False))


@pytest.mark.parametrize(
    "cap,expected", [(None, ["2026-12-01", "2026-12-23", "2026-12-29"]), (1, ["2026-12-01"])]
)
def test_smoke_window_is_inclusive_and_uses_all_eligible_days_unless_capped(
    cell_source, cap, expected
):
    dates = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-23", "2026-12-29", "2026-12-30"]
    namespace = {
        "pd": pd,
        "timedelta": timedelta,
        "TZ": "UTC",
        "SMOKE_DAYS": cap,
        "FIRST_DAY": "2026-12-01",
        "LAST_DAY": "2026-12-29",
        "coverage": pd.DataFrame(
            {
                "day": [pd.Timestamp(day).date() for day in dates],
                "eligible": [True, True, False, True, True, True],
            }
        ),
        "signals": pd.DataFrame(index=pd.to_datetime(dates, utc=True)),
    }
    source = cell_source("if SMOKE_DAYS is not None").split("warmup = ", 1)[0]
    exec(source, namespace)
    assert namespace["chosen"] == [pd.Timestamp(day).date() for day in expected]
    assert namespace["end"] == pd.Timestamp(expected[-1], tz="UTC") + pd.Timedelta(days=1)


def test_smoke_window_rejects_reversed_dates(cell_source):
    namespace = {"pd": pd, "SMOKE_DAYS": None, "FIRST_DAY": "2026-12-29", "LAST_DAY": "2026-12-01"}
    with pytest.raises(ValueError, match="FIRST_DAY must not be after LAST_DAY"):
        exec(cell_source("if SMOKE_DAYS is not None"), namespace)


@pytest.fixture
def chart_functions(cell_source):
    namespace = {"pd": pd}
    exec(cell_source("def build_trade_analysis"), namespace)
    return namespace


def test_trade_features_use_signal_candle_and_preceding_channel(chart_functions):
    build = chart_functions["build_trade_analysis"]
    signals = pd.DataFrame(
        {
            "open": [100, 110, 110],
            "high": [110, 120, 300],
            "low": [90, 100, 80],
            "close": [105, 115, 119.5],
        },
        index=pd.date_range("2026-12-01 12:00Z", periods=3, freq="15min"),
    )
    trades = [
        {
            "opened_at": "2026-12-01T12:45:00Z",
            "timestamp": "2026-12-01T12:50:00Z",
            "side": 1,
            "net_pnl": "40",
        }
    ]
    score = 2 * (119.5 - 90) / 30 - 1
    diag = [
        {
            "timestamp": "2026-12-01T12:45:00Z",
            "evaluated": "2026-12-01T12:30:00Z",
            "score": str(score),
            "side": 1,
        }
    ]
    frame = build(trades, diag, signals, 2, "America/Sao_Paulo")
    assert frame.channel_high.iloc[0] == 120
    assert frame.channel_low.iloc[0] == 90
    assert frame.channel_width.iloc[0] == 30
    assert frame.candle_variation.iloc[0] == 9.5
    assert frame.entry_minute.iloc[0] == 9 * 60 + 45
    assert frame.net_pnl.iloc[0] == 40
    assert frame.score.iloc[0] == pytest.approx(score)
    assert frame.direction.iloc[0] == "Long"
    diag[0]["score"] = "0.5"
    with pytest.raises(ValueError, match="reconstructed signal score"):
        build(trades, diag, signals, 2, "America/Sao_Paulo")


def test_trade_features_reject_missing_entry_and_handle_no_trades(chart_functions):
    build = chart_functions["build_trade_analysis"]
    signals = pd.DataFrame(
        {"open": [100, 110], "high": [110, 120], "low": [90, 100], "close": [105, 115]},
        index=pd.date_range("2026-12-01 12:00Z", periods=2, freq="15min"),
    )
    assert build([], [], signals, 1, "UTC").empty
    trades = [
        {
            "opened_at": "2026-12-01T12:30:00Z",
            "timestamp": "2026-12-01T12:31:00Z",
            "side": 1,
            "net_pnl": "0",
        }
    ]
    diag = [
        {
            "timestamp": "2026-12-01T12:15:00Z",
            "evaluated": "2026-12-01T12:00:00Z",
            "score": None,
            "side": 0,
        }
    ]
    with pytest.raises(ValueError, match="no valid entry diagnostic"):
        build(trades, diag, signals, 1, "UTC")


def test_trade_regions_report_counts_wins_and_net_pnl(chart_functions):
    summarize = chart_functions["trade_region_summary"]
    frame = pd.DataFrame(
        {"score": [0.8, 0.9, -0.9], "channel_width": [100, 105, 200], "net_pnl": [40, -60, 40]}
    )
    result = summarize(frame, bins=2)
    assert result.trades.sum() == 3
    assert result.wins.sum() == 2
    assert result.net_pnl.sum() == 20
    assert result.loc[result.trades == 2, "mean_pnl"].iloc[0] == -10
    assert summarize(frame.iloc[:0]).empty


@pytest.fixture
def comparison_viewer(cell_source):
    namespace = {"pd": pd}
    exec(cell_source("def comparison_chart_payload"), namespace)
    return namespace


def test_comparison_viewer_preserves_both_sources_and_unmatched_fills(comparison_viewer):
    chart = comparison_viewer["comparison_chart_payload"]
    start = pd.Timestamp("2026-12-16 12:00Z")
    timestamps = pd.date_range(start, periods=4, freq="15min")
    bars = pd.DataFrame(
        {
            "open": [100, 105, 110, 115],
            "high": [110, 115, 120, 125],
            "low": [90, 95, 100, 105],
            "close": [105, 110, 115, 120],
            "volume": [20, 21, 22, 23],
        },
        index=timestamps,
    )
    reference = pd.DataFrame(
        [
            {
                "opened_at": timestamps[0],
                "timestamp": timestamps[1] + pd.Timedelta(seconds=40),
                "side": 1,
                "volume": 1,
                "entry_price": 105,
                "exit_price": 110,
                "points": 5,
                "reason": "take_profit",
            },
            {
                "opened_at": timestamps[2],
                "timestamp": timestamps[3],
                "side": -1,
                "volume": 1,
                "entry_price": 110,
                "exit_price": 115,
                "points": -5,
                "reason": "stop_loss",
            },
        ]
    )
    engine = [
        {
            "opened_at": timestamps[0].isoformat(),
            "timestamp": timestamps[1].isoformat(),
            "side": 1,
            "volume": "1",
            "entry_price": "105",
            "exit_price": "110",
            "net_pnl": "1",
            "reason": "take_profit",
        },
        {
            "opened_at": timestamps[1].isoformat(),
            "timestamp": timestamps[2].isoformat(),
            "side": 1,
            "volume": "1",
            "entry_price": "110",
            "exit_price": "105",
            "net_pnl": "-1",
            "reason": "stop_loss",
        },
    ]
    comparison = pd.DataFrame(
        [
            {
                "opened_at": timestamps[0],
                "_merge": "both",
                "entry_match": True,
                "outcome_match": True,
            },
            {
                "opened_at": timestamps[1],
                "_merge": "right_only",
                "entry_match": False,
                "outcome_match": False,
            },
            {
                "opened_at": timestamps[2],
                "_merge": "left_only",
                "entry_match": False,
                "outcome_match": False,
            },
        ]
    )
    payload = chart(bars, [start.date()], reference, engine, comparison, "America/Sao_Paulo", 0.2)
    day = payload["days"][0]
    assert day["times"] == ["09:00", "09:15", "09:30", "09:45"]
    assert day["volume"] == [20, 21, 22, 23]
    assert len(day["trades"]) == 4
    by_status = {(t["source"], t["status"]): t for t in day["trades"]}
    assert by_status["MT5", "matched outcome"]["exit_time"] == "2026-12-16 09:15:40 -0300"
    assert by_status["MT5", "matched outcome"]["pnl"] == 1
    assert by_status["Engine", "Engine only"]["entry"] == 1
    assert by_status["MT5", "MT5 only"]["entry"] == 2
    assert by_status["MT5", "MT5 only"]["exit_price"] == 115
    page = comparison_viewer["comparison_chart_html"](payload)
    assert 'id="prev"' in page and 'id="next"' in page
    assert "09:15:40" in page and "Engine only" in page and "MT5 only" in page


@pytest.mark.parametrize(
    "exit_price, reason, candle",
    [(118, "take_profit", 0), (125, "take_profit", 1), (118, "signal", 1)],
)
def test_viewer_draws_engine_exit_on_the_candle_that_filled_it(
    comparison_viewer, exit_price, reason, candle
):
    # A 12:15 stamp is either the close of the 12:00 candle or a fill at the 12:15 open.
    timestamps = pd.date_range("2026-12-16 12:00Z", periods=2, freq="15min")
    bars = pd.DataFrame(
        {"open": [100, 125], "high": [120, 130], "low": [90, 122], "close": [115, 128],
         "volume": [1, 1]},
        index=timestamps,
    )
    engine = [
        {"opened_at": timestamps[0], "timestamp": timestamps[1], "side": 1, "volume": "1",
         "entry_price": "100", "exit_price": str(exit_price), "net_pnl": "1", "reason": reason}
    ]
    comp = pd.DataFrame(
        [{"opened_at": timestamps[0], "_merge": "right_only",
          "entry_match": False, "outcome_match": False}]
    )
    payload = comparison_viewer["comparison_chart_payload"](
        bars, [timestamps[0].date()], pd.DataFrame(), engine, comp, "UTC", 0.2
    )
    assert payload["days"][0]["trades"][0]["exit"] == candle


def test_comparison_viewer_handles_no_trades_and_rejects_missing_m15(comparison_viewer):
    chart = comparison_viewer["comparison_chart_payload"]
    start = pd.Timestamp("2026-12-16 12:00Z")
    bars = pd.DataFrame(
        {"open": [100], "high": [110], "low": [90], "close": [105], "volume": [1]},
        index=pd.DatetimeIndex([start]),
    )
    payload = chart(bars, [start.date()], pd.DataFrame(), [], pd.DataFrame(), "UTC", 0.2)
    assert payload["days"][0]["trades"] == []
    trade = {
        "opened_at": start,
        "timestamp": start + pd.Timedelta(minutes=15),
        "side": 1,
        "volume": 1,
        "entry_price": 100,
        "exit_price": 105,
        "points": 5,
        "reason": "tp",
    }
    comp = pd.DataFrame(
        [{"opened_at": start, "_merge": "left_only", "entry_match": False, "outcome_match": False}]
    )
    with pytest.raises(ValueError, match="M15 candle missing"):
        chart(bars, [start.date()], pd.DataFrame([trade]), [], comp, "UTC", 0.2)
