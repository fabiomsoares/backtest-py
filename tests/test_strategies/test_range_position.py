from dataclasses import replace
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
import pytest

from backtest.models.market_data import BarData, TimeFrame, TimeUnit
from backtest.models.simulation import ActionType
from backtest.strategies.range_position import (
    RangePositionAlgorithm,
    RangePositionSettings,
    range_score,
)
from backtest.validation.range_position import (
    compare_trades,
    coverage_days,
    parse_mt5_log,
    read_inputs,
    settings_from_inputs,
)
from tests.test_core.test_causal_momentum import setup, bar
from backtest.core.causal_momentum import run_momentum


def candle(stamp, close, high="110", low="100"):
    return BarData(
        "WIN",
        TimeFrame(TimeUnit.MINUTE, 15),
        stamp,
        (Decimal(high) + Decimal(low)) / 2,
        Decimal(high),
        Decimal(low),
        Decimal(close),
        Decimal("1"),
    )


def state(history, stamp=None, positions=()):
    return SimpleNamespace(
        timestamp=stamp or history[-1].timestamp + timedelta(minutes=15),
        current_bar=history[-1],
        history=history,
        positions=positions,
        pending_orders=(),
        parameters={},
    )


def test_range_excludes_evaluated_candle_and_does_not_clamp_score():
    start = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    history = [candle(start, "105"), candle(start + timedelta(minutes=15), "115", "120", "95")]
    assert range_score(history, 1) == Decimal("2")
    assert range_score(history[:1], 1) is None
    assert range_score([candle(start, "100", "100", "100"), history[-1]], 1) is None


@pytest.mark.parametrize("countertrend,side", [(False, 1), (True, -1)])
def test_cross_uses_previous_candles_own_range_and_inclusive_threshold(countertrend, side):
    start = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    history = [
        candle(start, "105"),
        candle(start + timedelta(minutes=15), "105"),
        candle(start + timedelta(minutes=30), "109"),
    ]
    algo = RangePositionAlgorithm(
        timezone.utc, RangePositionSettings(lookback=1, cross_only=True, countertrend=countertrend)
    )
    assert tuple(algo.on_bar(state(history)))[0].side == side
    history.append(candle(start + timedelta(minutes=45), "109"))
    assert tuple(algo.on_bar(state(history))) == ()


def test_limits_count_fills_and_net_closes_and_reset_each_calendar_day():
    start = datetime(2025, 1, 2, 10, tzinfo=timezone.utc)
    history = [candle(start, "105"), candle(start + timedelta(minutes=15), "109")]
    algo = RangePositionAlgorithm(timezone.utc, RangePositionSettings(lookback=1))
    assert tuple(algo.on_bar(state(history)))
    algo.on_order_filled({"action": "OPEN", "filled_at": start.isoformat()})
    algo.on_trade_closed({"timestamp": start.isoformat(), "net_pnl": "-0.5"})
    assert tuple(algo.on_bar(state(history))) == ()
    assert tuple(algo.on_bar(state(history, start + timedelta(days=1))))
    algo.on_trade_closed({"timestamp": (start + timedelta(days=1)).isoformat(), "net_pnl": "0"})
    assert algo.wins == algo.losses == 0


def test_schedule_end_exclusive_overnight_and_outward_stop_rounding():
    start = datetime(2025, 1, 2, 10, tzinfo=timezone.utc)
    history = [candle(start, "105"), candle(start + timedelta(minutes=15), "109")]
    algo = RangePositionAlgorithm(timezone.utc, RangePositionSettings(lookback=1))
    assert not tuple(algo.on_bar(state(history, start.replace(hour=17))))
    position = SimpleNamespace(id=__import__("uuid").uuid4(), signed_volume=Decimal("1"))
    actions = tuple(
        algo.on_market_open(state(history, start.replace(hour=17, minute=31), (position,)))
    )
    assert actions[0].action_type == ActionType.CLOSE
    assert actions[0].metadata["reason"] == "hard_close"
    action = tuple(algo.on_bar(state(history)))[0]
    fill = algo.prepare_fill(action, Decimal("1002"))
    assert fill.stop_loss == 700 and fill.take_profit == 1205
    overnight = RangePositionAlgorithm(
        timezone.utc, replace(algo.settings, start=time(22), end=time(2))
    )
    assert tuple(overnight.on_bar(state(history, start.replace(hour=23))))
    assert not tuple(overnight.on_bar(state(history, start.replace(hour=3))))


def test_hard_close_runs_once_per_day_even_for_an_overnight_entry_window():
    start = datetime(2025, 1, 2, 23, tzinfo=timezone.utc)
    history = [candle(start - timedelta(minutes=15), "105"), candle(start, "109")]
    algo = RangePositionAlgorithm(
        timezone.utc, RangePositionSettings(lookback=1, start=time(22), end=time(2))
    )
    assert not tuple(algo.on_market_open(state(history, start.replace(hour=17, minute=30))))
    position = SimpleNamespace(id=__import__("uuid").uuid4(), signed_volume=Decimal("1"))
    assert not tuple(algo.on_market_open(state(history, start, (position,))))
    assert tuple(algo.on_market_open(state(history, start + timedelta(days=1), (position,))))


def test_independent_m15_signals_m1_stops_spread_limits_and_hard_close():
    start = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    signal = [
        candle(start - timedelta(minutes=15), "105"),
        candle(start, "109"),
        candle(start + timedelta(minutes=15), "109"),
    ]
    account, pair, rules, policy = setup()
    algo = RangePositionAlgorithm(
        timezone.utc,
        RangePositionSettings(
            lookback=1,
            start=time(9),
            hard_close=time(9, 17),
            stop_points=Decimal("10"),
            take_points=Decimal("10"),
        ),
    )
    m1 = [bar(start + timedelta(minutes=i), "110", "110") for i in range(19)]
    result = run_momentum(
        m1,
        account,
        pair,
        Decimal("1"),
        replace(rules, spread=Decimal("5")),
        policy,
        start + timedelta(minutes=19),
        True,
        custom_algorithm=algo,
        execution_policy=algo,
        signal_bars=signal,
        working_timeframe_minutes=15,
    )
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["opened_at"] == (start + timedelta(minutes=15)).isoformat()
    assert trade["timestamp"] == (start + timedelta(minutes=17)).isoformat()
    assert trade["entry_price"] == "115" and trade["exit_price"] == "110"
    assert trade["reason"] == "hard_close"
    assert result["open_positions"] == []
    assert algo.entries == algo.losses == 1
    assert not any(row["evaluated"] == signal[-1].timestamp.isoformat() for row in algo.diagnostics)


def test_m1_protection_updates_day_limit_before_next_signal():
    start = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    signal = [
        candle(start - timedelta(minutes=15), "105"),
        candle(start, "109"),
        candle(start + timedelta(minutes=15), "109"),
        candle(start + timedelta(minutes=30), "109"),
    ]
    account, pair, rules, policy = setup()
    algo = RangePositionAlgorithm(
        timezone.utc,
        RangePositionSettings(
            lookback=1, start=time(9), stop_points=Decimal("5"), take_points=Decimal("5")
        ),
    )
    m1 = [bar(start + timedelta(minutes=i), "110", "110") for i in range(32)]
    m1[16] = bar(start + timedelta(minutes=16), "110", "105")
    result = run_momentum(
        m1,
        account,
        pair,
        Decimal("1"),
        rules,
        policy,
        start + timedelta(minutes=32),
        True,
        custom_algorithm=algo,
        execution_policy=algo,
        signal_bars=signal,
    )
    assert len(result["trades"]) == 1
    assert result["trades"][0]["reason"] == "stop_loss"
    assert algo.entries == 1


@pytest.mark.parametrize("basis,exit_minute", [("quote", 18), ("last", 17)])
def test_exchange_short_take_triggers_on_last_not_ask(basis, exit_minute):
    start = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    signal = [
        candle(start - timedelta(minutes=15), "105"),
        candle(start, "101"),
        candle(start + timedelta(minutes=15), "101"),
    ]
    account, pair, rules, policy = setup()
    algo = RangePositionAlgorithm(
        timezone.utc,
        RangePositionSettings(
            lookback=1, start=time(9), stop_points=Decimal("10"), take_points=Decimal("5")
        ),
    )
    m1 = [bar(start + timedelta(minutes=i), "110", "110") for i in range(19)]
    m1[16] = bar(start + timedelta(minutes=16), "110", "105")
    m1[17] = bar(start + timedelta(minutes=17), "105", "100")
    result = run_momentum(
        m1,
        account,
        pair,
        Decimal("1"),
        replace(rules, spread=Decimal("5"), protection_basis=basis),
        policy,
        start + timedelta(minutes=19),
        True,
        custom_algorithm=algo,
        execution_policy=algo,
        signal_bars=signal,
    )
    trade = result["trades"][0]
    assert trade["reason"] == "take_profit"
    assert trade["exit_price"] == "105"
    assert trade["timestamp"] == (start + timedelta(minutes=exit_minute)).isoformat()


def test_log_parser_and_comparison_do_not_hide_unmatched_trades(tmp_path):
    settings = RangePositionSettings()
    inputs = (
        "InpLookback=130\nInpThreshold=0.8\nInpThresholdCrossOnly=false\nInpRegime=0\n"
        "InpStartTime=09:30\nInpEndTime=17:00\nInpHardCloseTime=17:30\n"
        "InpMaxOpenPositions=1\nInpMaxOpenVolume=1.0\nInpMaxPositionsPerDay=5\n"
        "InpMaxLossesPerDay=1\nInpMaxWinsPerDay=2\nInpVolume=1.0\n"
        "InpStopLossPoints=300\nInpTakeProfitPoints=200\nInpCorrectStopsAfterFill=true\n"
    )
    assert settings_from_inputs(read_inputs(inputs)) == settings
    path = tmp_path / "tester.log"
    text = inputs + (
        "from 2023.04.03 00:00 to 2023.04.04 00:00 started\n"
        "2023.04.03 10:00:00   FILL | BUY 1.00 WIN @ 1000 | SL @ 700 & TP @ 1200"
        " | DEAL_ENTRY_IN | Reason=DEAL_REASON_EXPERT | Deal=2\n"
        "2023.04.03 10:01:40   FILL | SELL 1.00 WIN @ 1200 | SL @ 700 & TP @ 1200"
        " | DEAL_ENTRY_OUT | Reason=DEAL_REASON_TP | Deal=3\nfinal balance 100040.00 BRL\n"
    )
    path.write_text(text, encoding="utf-16")
    reference = parse_mt5_log(path, timezone.utc)["trades"]
    actual = reference.to_dict("records")
    actual[0]["timestamp"] = pd.Timestamp("2023-04-03 10:02Z")
    result = compare_trades(reference.copy(), actual)
    assert result.outcome_match.all()
    assert not result.exact_match.any()
    assert not compare_trades(reference.copy(), []).outcome_match.any()
    path.write_text(text.replace("DEAL_ENTRY_OUT", "DEAL_ENTRY_INOUT"), encoding="utf-16")
    with pytest.raises(ValueError, match="unsupported"):
        parse_mt5_log(path, timezone.utc)


def test_coverage_rejects_an_internal_gap_not_overnight_closures():
    start = pd.Timestamp("2023-04-03", tz="UTC")
    minutes = pd.date_range(
        start + pd.Timedelta(hours=9), start + pd.Timedelta(hours=17, minutes=30), freq="min"
    )
    assert coverage_days(
        minutes, minutes[::15], start, start + pd.Timedelta(days=1), timezone.utc
    ).eligible.all()
    coverage = coverage_days(
        minutes.delete(50), minutes[::15], start, start + pd.Timedelta(days=1), timezone.utc
    )
    assert coverage.missing_m1.iloc[0] == 1 and not coverage.eligible.iloc[0]

    with pytest.raises(ValueError, match="execution_start"):
        coverage_days(
            minutes,
            minutes[::15],
            start,
            start + pd.Timedelta(days=1),
            timezone.utc,
            execution_start=time(18),
        )


def test_independent_signal_data_allows_missing_m1_before_entry_start_only():
    start = pd.Timestamp("2026-12-01", tz="UTC")
    minutes = pd.date_range(
        start + pd.Timedelta(hours=9), start + pd.Timedelta(hours=17, minutes=30), freq="min"
    )
    coverage = coverage_days(
        minutes[3:],
        minutes[::15],
        start,
        start + pd.Timedelta(days=1),
        timezone.utc,
        execution_start=time(9, 30),
    )
    assert coverage.eligible.iloc[0]
    coverage = coverage_days(
        minutes.delete(31),
        minutes[::15],
        start,
        start + pd.Timedelta(days=1),
        timezone.utc,
        execution_start=time(9, 30),
    )
    assert coverage.missing_m1.iloc[0] == 1 and not coverage.eligible.iloc[0]
