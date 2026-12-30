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
    for cell_id in ("oracle-functions", "chart-functions", "search-functions",
                    "backtest-functions", "nn-functions", "ga-functions"):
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


def test_features_ignore_the_decision_candle(methods):
    bars = session([1000, 1010, 1020, 1000, 1100])
    first, _ = methods["build_dataset"](bars, 5, 5, 5, 50)
    changed = bars.copy()
    changed.iloc[-1] = [1300, 9000, 1, 5000, 99]
    second, _ = methods["build_dataset"](changed, 5, 5, 5, 50)
    pd.testing.assert_frame_equal(first[methods["FEATURE_COLUMNS"]],
                                  second[methods["FEATURE_COLUMNS"]])


def test_chart_payload_places_trades_on_session_candles(methods):
    bars = session([1000, 1000, 1000, 1000, 1200])
    _, trades = methods["build_dataset"](bars, 5, 5, 5, 50)
    payload = methods["chart_payload"](bars, trades, "09:15", 15, "17:30")
    assert payload["days"][0]["trades"] == [[3, 4, 1, 185.0, 1007.5, 1192.5, "hard_close"]]
    assert "2026-01-05" in methods["chart_html"](payload)


def three_sessions():
    opens = [1000, 1000, 1000, 1000, 1200, 1400, 1300, 1100]
    days = [session(opens) for _ in range(3)]
    for offset, day in enumerate(days):
        day.index = day.index + pd.Timedelta(days=offset)
    return pd.concat(days)


def test_context_is_relative_to_the_current_candle(methods):
    window = np.array([[[99, 102, 98, 101, 9], [101, 103, 99, 100, 99]]], dtype=float)
    prices, volume = methods["context_features"](window)
    np.testing.assert_allclose(prices[0], [-1, 2, -2, 1, 1, 3, -1, 0])
    np.testing.assert_allclose(volume[0], [np.log(10 / 100), 0])


def test_search_uses_only_earlier_sessions(methods):
    bars = three_sessions()
    dataset, _ = methods["build_dataset"](bars, 5, 5, 5, 50)
    index = methods["build_index"](bars, dataset, 3)
    matches, searched = methods["query_time"](index, "2026-01-06 09:25", k=50)
    assert searched == len(matches) == 4
    assert (matches["date"] == pd.Timestamp("2026-01-05")).all()
    assert matches["distance"].iloc[0] == pytest.approx(0, abs=1e-3)
    assert matches["decision_time"].iloc[0] == pd.Timestamp("2026-01-05 09:25")
    with pytest.raises(ValueError, match="earlier session"):
        methods["query_time"](index, "2026-01-05 09:25")

    # A new context needs only completed candles: nothing about the next open.
    new_matches, _ = methods["query_candles"](index, bars.loc[:"2026-01-06 09:20"], k=1)
    assert new_matches["distance"].iloc[0] == pytest.approx(0, abs=1e-3)
    assert methods["lean"](matches) == "TIE: 1 buy vs 1 sell, 2 flat"


def test_batch_search_matches_single_queries_on_earlier_sessions(methods):
    # Random walks, so no two contexts are equally near.
    random = np.random.default_rng(3)
    days = [session(1000 + 5 * random.integers(-30, 31, size=12).cumsum()) for _ in range(3)]
    for offset, day in enumerate(days):
        day.index = day.index + pd.Timedelta(days=offset)
    bars = pd.concat(days)
    dataset, _ = methods["build_dataset"](bars, 5, 5, 5, 50)
    second = pd.Timestamp("2026-01-06")
    index = methods["build_index"](bars, dataset, 3, scale_before=second)
    found = methods["neighbor_search"](index, second, k_max=3)

    assert min(found) >= second
    for when, (votes, distances) in found.items():
        matches, _ = methods["query_time"](index, when, k=3)
        expected = matches["signal"].map({"buy": 1, "sell": -1, "flat": 0}).tolist()
        assert votes.tolist() == expected
        np.testing.assert_allclose(distances, matches["distance"], atol=1e-3)


@pytest.mark.parametrize("allow_flips", [True, False])
def test_backtest_fills_at_opens_with_costs_flips_and_hard_close(methods, allow_flips):
    bars = session([1000, 1000, 1000, 1000, 1200, 1400, 1300, 1100])
    dataset, _ = methods["build_dataset"](bars, 5, 10, 5, 50)
    times = dataset["decision_time"].tolist()  # 09:15 to 09:35, the last is the hard close

    def answer(*votes, distance=0.5):
        return np.array(votes, dtype=np.int8), np.full(len(votes), distance)

    neighbors = {times[0]: answer(1, 1, 0), times[1]: answer(1, -1, 0),
                 times[2]: answer(-1, -1, 0), times[3]: answer(-1, -1, distance=2.0)}
    result = methods["run_backtest"](
        dataset, neighbors, dataset["date"].iloc[0], k=3, max_distance=1.0, min_lead=2,
        allow_flips=allow_flips, spread=10, slippage=5, fee=0.5)
    trades = [(t["side"], float(t["entry_price"]), float(t["exit_price"]), float(t["net_pnl"]))
              for t in result.trades]

    # 10 points (R$ 2) per order and R$ 0.50 per round trip, at a R$ 0.20 point value.
    long_trade = (1, 1000, 1400, pytest.approx(400 * 0.2 - 4.5))
    short_trade = (-1, 1400, 1100, pytest.approx(300 * 0.2 - 4.5))
    assert trades == ([long_trade, short_trade] if allow_flips else [long_trade])
    metrics, daily = methods["backtest_report"](result)
    assert metrics["net profit (R$)"] == pytest.approx(sum(t[3] for t in trades))
    assert metrics["fees (R$)"] == pytest.approx(0.5 * len(trades))  # nothing on opening
    assert metrics["gross profit before costs (R$)"] - (
        metrics["spread and slippage (R$)"] + metrics["fees (R$)"]) == pytest.approx(
        metrics["net profit (R$)"])
    assert daily["trades"].sum() == len(trades)


@pytest.mark.parametrize("allow_flips", [True, False])
def test_stops_and_targets_match_between_engine_and_fast_simulator(methods, allow_flips):
    random = np.random.default_rng(11)
    days = []
    for offset in range(4):
        day = session(100000 + 5 * random.integers(-40, 41, size=40).cumsum())
        day["high"] = day["open"] + 5 * random.integers(0, 40, size=40)
        day["low"] = day["open"] - 5 * random.integers(0, 40, size=40)
        day.index = day.index + pd.Timedelta(days=offset)
        days.append(day)
    bars = pd.concat(days)
    dataset, _ = methods["build_dataset"](bars, 5, 10, 10, 50)
    signals = {when: int(random.integers(-1, 2)) for when in dataset["decision_time"]}
    first = dataset["date"].iloc[0]

    result = methods["run_signals"](
        dataset, signals, first, allow_flips, spread=10, slippage=10, fee=0.5, bars=bars,
        stop_loss=100, take_profit=200)
    fast = methods["simulate"](
        methods["simulation_data"](dataset, bars, first), signals, 100, 200, allow_flips)

    assert {trade["reason"] for trade in result.trades} >= {"stop_loss", "take_profit"}
    np.testing.assert_allclose([float(trade["net_pnl"]) for trade in result.trades], fast)


def test_stop_is_assumed_before_target_in_the_same_candle(methods):
    market = {"time": [1, 2], "open": [1000, 1000], "high": [2000, 1000],
              "low": [900, 1000], "last": [False, True]}
    for side, stop in ((1, 100), (-1, 1000)):
        results = methods["simulate"](market, {1: side}, stop, 100, spread=0, slippage=0, fee=0)
        np.testing.assert_allclose(results, [-20 if side == 1 else -200])


def test_network_inputs_use_completed_candles_only(methods):
    bars = three_sessions()
    dataset, _ = methods["build_dataset"](bars, 5, 5, 5, 50)
    rows, inputs = methods["network_inputs"](bars, dataset, 3)
    changed = bars.copy()
    changed.iloc[-2:] = [1300, 9000, 1, 5000, 99]  # the last two decision candles
    _, other = methods["network_inputs"](changed, dataset, 3)

    assert inputs.shape == (len(rows), 3, 6)
    np.testing.assert_array_equal(inputs[-1], other[-1])
    np.testing.assert_allclose(inputs[:, -1, 3:5], 0)  # current close and volume


def test_cutoffs_use_earlier_sessions_only(methods):
    dates = np.repeat([1, 2, 3], 4)
    probabilities = np.tile(np.linspace(0.1, 0.4, 12)[:, None], 3)
    period = dates >= 2
    cutoffs = methods["adaptive_cutoffs"](
        methods["cutoff_history"](dates, probabilities, period, window=1), share=0)

    # The highest probability of the one session before each session.
    np.testing.assert_allclose(cutoffs[0], np.repeat(probabilities[[3, 7], 1], 4))
    changed = probabilities.copy()
    changed[8:] = 0.99  # the last session does not move its own cutoff
    np.testing.assert_allclose(cutoffs, methods["adaptive_cutoffs"](
        methods["cutoff_history"](dates, changed, period, window=1), share=0))


def test_fitness_requires_trades_in_every_block(methods):
    fitness = methods["fitness_of"]
    assert fitness([np.array([10.0, -4.0]), np.array([-3.0, 20.0])], 2) == 23 - 7
    assert fitness([np.array([10.0, 10.0, 10.0]), np.array([])], 1) < -1e8


def test_genetic_search_finds_the_best_genes(methods):
    best, history = methods["genetic_search"](
        lambda genes: -((genes["a"] - 30) ** 2) - (genes["b"] + 2) ** 2,
        {"a": (0, 100), "b": (-5, 5)}, population=30, generations=30)

    assert best["a"] == pytest.approx(30, abs=1)
    assert best["b"] == pytest.approx(-2, abs=0.5)
    assert [item["best"] for item in history] == sorted(item["best"] for item in history)


def test_signals_separate_flips_and_read_by_position(methods):
    bars = three_sessions()
    dataset, _ = methods["build_dataset"](bars, 5, 5, 5, 50)
    index = methods["build_index"](bars, dataset, 3)
    rows = index["rows"].iloc[:4]
    # flat entry, hold, flip to short, hold (the forced last exit is not searchable)
    assert rows["event"].tolist() == ["open_long", "hold_long", "flip_to_short", "hold_short"]
    assert rows["signal"].tolist() == ["buy", "flat", "sell", "flat"]
    assert rows["kind"].tolist() == ["open", "wait", "flip", "wait"]

    def orders(position):
        return methods["my_orders"](index, rows, 4, position)["share_pct"].to_dict()

    assert orders(0) == {"buy (open long)": 25, "sell (open short)": 25, "do nothing": 50}
    assert orders(1) == {"sell 1 (close long)": 0, "sell 2 (flip to short)": 25,
                         "do nothing": 75}
    assert orders(-1) == {"buy 1 (close short)": 0, "buy 2 (flip to long)": 25,
                          "do nothing": 75}

