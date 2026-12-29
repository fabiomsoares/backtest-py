import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


NOTEBOOK = Path(__file__).resolve().parents[1] / "examples/analysis/oracle_trade_labels.ipynb"


@pytest.fixture(scope="module")
def methods():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    namespace = {"np": np, "pd": pd, "json": json}
    for cell_id in ("oracle-functions", "chart-functions"):
        source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == cell_id)
        exec(compile("".join(source), str(NOTEBOOK), "exec"), namespace)
    return namespace


def session(opens, start="09:00"):
    opens = np.asarray(opens, dtype=float)
    return pd.DataFrame(
        {"open": opens, "high": opens + 5, "low": opens - 5, "close": opens, "volume": 1.0},
        index=pd.date_range(f"2026-01-05 {start}", periods=len(opens), freq="5min"),
    )


def brute_force(opens, can_enter, cost, min_profit, penalty):
    best = [0.0] * len(opens)
    for j in range(1, len(opens)):
        values = [best[i] + abs(opens[j] - opens[i]) - cost - penalty for i in range(j)
                  if can_enter[i] and abs(opens[j] - opens[i]) - cost >= min_profit]
        best[j] = max([best[j - 1], *values])
    return best[-1]


@pytest.mark.parametrize("penalty", [0, 40])
def test_best_trades_is_optimal_and_respects_limits(methods, penalty):
    random = np.random.default_rng(7)
    for _ in range(50):
        opens = 1000 + 5 * random.integers(-20, 21, size=12).cumsum()
        can_enter = random.random(12) < 0.8
        trades = methods["best_trades"](opens, can_enter, 15, 50, penalty)
        nets = [abs(opens[b] - opens[a]) - 15 for a, b in trades]
        assert all(net >= 50 for net in nets)
        assert all(can_enter[a] and a < b for a, b in trades)
        assert all(first[1] <= second[0] for first, second in zip(trades, trades[1:]))
        assert sum(nets) - penalty * len(nets) == brute_force(opens, can_enter, 15, 50, penalty)


def test_flip_waits_for_the_first_entry_and_charges_costs(methods):
    # 09:00-09:10 holds a huge move that must be ignored.
    bars = session([5000, 1000, 1000, 1000, 1200, 1400, 1300, 1100])
    dataset, trades = methods["build_dataset"](bars, 5, spread=10, slippage=5, min_profit=50)
    assert trades["side"].tolist() == ["long", "short"]
    assert trades["entry_time"].dt.strftime("%H:%M").tolist() == ["09:15", "09:25"]
    assert trades["net_points"].tolist() == [380, 280]
    assert trades["entry_price"].tolist() == [1010, 1390]
    assert trades["exit_reason"].tolist() == ["flip", "hard_close"]
    assert dataset["event"].tolist() == [
        "open_long", "hold_long", "flip_to_short", "hold_short", "close_short"]
    assert dataset["action"].tolist() == ["buy", "none", "sell", "none", "buy"]
    assert dataset["order_contracts"].tolist() == [1, 0, 2, 0, 1]


def test_position_is_closed_by_the_hard_close(methods):
    bars = session([1000, 1000, 1100, 1200, 1300, 5000], start="17:10")
    dataset, trades = methods["build_dataset"](bars, 5, 5, 5, 50, warmup=5)
    assert trades["exit_time"].dt.strftime("%H:%M").tolist() == ["17:30"]
    assert dataset["decision_time"].max() == pd.Timestamp("2026-01-05 17:30")
    assert dataset.iloc[-1][["event", "hard_close", "can_enter"]].tolist() == [
        "close_long", True, False]


def test_late_session_waits_fifteen_minutes(methods):
    bars = session([1000, 2000, 2000, 1000, 1500], start="13:00")
    dataset, trades = methods["build_dataset"](bars, 5, 5, 5, 50)
    assert trades["entry_time"].dt.strftime("%H:%M").tolist() == ["13:15"]
    assert dataset["decision_time"].min() == pd.Timestamp("2026-01-05 13:15")


def test_features_ignore_the_decision_candle_after_its_open(methods):
    bars = session([1000, 1010, 1020, 1000, 1100])
    first, _ = methods["build_dataset"](bars, 5, 5, 5, 50)
    changed = bars.copy()
    changed.iloc[-1, changed.columns.get_indexer(["high", "low", "close", "volume"])] = [
        9000, 1, 5000, 99]
    second, _ = methods["build_dataset"](changed, 5, 5, 5, 50)
    pd.testing.assert_frame_equal(first[methods["FEATURE_COLUMNS"]],
                                  second[methods["FEATURE_COLUMNS"]])
    assert first["next_open_pct"].iloc[-1] == pytest.approx(10)


def test_chart_payload_places_trades_on_session_candles(methods):
    bars = session([1000, 1000, 1000, 1000, 1200])
    _, trades = methods["build_dataset"](bars, 5, 5, 5, 50)
    payload = methods["chart_payload"](bars, trades, "09:15", 15, "17:30")
    assert payload["days"][0]["trades"] == [[3, 4, 1, 185.0, 1007.5, 1192.5, "hard_close"]]
    assert "2026-01-05" in methods["chart_html"](payload)
