from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from backtest.core.causal_momentum import LinearExecutionRules, run_momentum
from backtest.core.tax_ledger import TaxPolicy
from backtest.models.financial_entities import (
    Account,
    Asset,
    AssetType,
    Broker,
    TaxRegime,
    TraderAgent,
    TradingPair,
)
from backtest.models.market_data import BarData, TimeFrame, TimeUnit


def setup():
    currency = Asset("BRL", "Real", AssetType.CURRENCY)
    asset = Asset("WIN", "WIN", AssetType.INDICE)
    broker = Broker("XP", "XP")
    account = Account(TraderAgent("test"), currency, broker, TaxRegime("test"))
    pair = TradingPair(asset, currency, "WIN")
    rules = LinearExecutionRules(Decimal("5"), Decimal("1"), Decimal("155"), Decimal("0.50"))
    policy = TaxPolicy(timezone.utc, Decimal(".01"), Decimal(".20"), True, True, 2)
    return account, pair, rules, policy


def bar(timestamp, opening, close):
    opening, close = Decimal(opening), Decimal(close)
    return BarData(
        "WIN",
        TimeFrame(TimeUnit.MINUTE, 1),
        timestamp,
        opening,
        max(opening, close),
        min(opening, close),
        close,
        Decimal("1"),
    )


def execute(bars, end, allow_negative=True):
    account, pair, rules, policy = setup()
    return run_momentum(bars, account, pair, Decimal("1"), rules, policy, end, allow_negative)


def test_next_open_fills_gap_fee_tax_and_pending_order():
    start = datetime(2025, 1, 31, 23, 55, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "110"),
        bar(start + timedelta(minutes=3), "120", "130"),
        bar(start + timedelta(minutes=4), "140", "150"),
    ]
    result = execute(bars, datetime(2025, 2, 1, tzinfo=timezone.utc))
    trade = result["trades"][0]
    assert trade["opened_at"] == "2025-01-31T23:58:00+00:00"
    assert trade["timestamp"] == "2025-01-31T23:59:00+00:00"
    assert trade["entry_price"] == "120" and trade["exit_price"] == "140"
    assert trade["net_pnl"] == "3.50"
    assert result["payoff"] == "2.80"
    assert len(result["tax_settlements"]) == 2
    assert result["tax_settlements"][0]["withholding"] == Decimal("0.04")
    assert result["tax_settlements"][1]["cash_due"] == Decimal("0.66")
    assert result["order_history"][-1]["status"] == "pending"
    assert result["open_position"] is None


def test_open_position_and_partial_month_tax_remain_unsettled():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [bar(start, "100", "110"), bar(start + timedelta(minutes=1), "120", "130")]
    result = execute(bars, start + timedelta(minutes=2))
    assert result["open_position"]["entry_price"] == Decimal("120")
    assert result["order_history"][-1]["action"] == "CLOSE"
    assert result["order_history"][-1]["status"] == "pending"
    assert result["trades"] == []
    assert result["payoff"] == "2"
    assert result["tax_settlements"] == []


def test_position_history_marks_previous_close_before_next_open_fill():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "110"),
        bar(start + timedelta(minutes=1), "120", "130"),
        bar(start + timedelta(minutes=2), "140", "150"),
    ]

    result = execute(bars, start + timedelta(minutes=3))
    history = result["position_history"]

    assert [row["status"] for row in history] == ["OPEN", "OPEN", "CLOSED"]
    assert [row["timestamp"] for row in history] == [
        (start + timedelta(minutes=1)).isoformat(),
        (start + timedelta(minutes=2)).isoformat(),
        (start + timedelta(minutes=2)).isoformat(),
    ]
    assert [row["current_price"] for row in history] == ["120", "130", "140"]
    assert history[1]["unrealized_pnl"] == "2"
    assert len({row["position_id"] for row in history}) == 1


def test_position_history_records_one_open_when_next_bar_follows_gap():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [bar(start, "100", "110"), bar(start + timedelta(minutes=3), "120", "130")]

    result = execute(bars, start + timedelta(minutes=4))
    history = result["position_history"]

    assert [(row["timestamp"], row["status"], row["current_price"]) for row in history] == [
        ((start + timedelta(minutes=3)).isoformat(), "OPEN", "120"),
        ((start + timedelta(minutes=4)).isoformat(), "OPEN", "130"),
    ]


def test_zero_balance_rejects_margin_unless_negative_allowed():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [bar(start, "100", "110"), bar(start + timedelta(minutes=1), "120", "130")]
    result = execute(bars, start + timedelta(minutes=2), allow_negative=False)
    assert result["order_history"][0]["status"] == "rejected_insufficient_margin"
    assert result["open_position"] is None
    result = execute(bars, start + timedelta(minutes=2), allow_negative=True)
    assert result["balance_history"][1]["available"] == "-155"


def test_future_bar_close_does_not_change_earlier_fill():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    first = bar(start, "100", "110")
    a = execute(
        [first, bar(start + timedelta(minutes=1), "120", "130")], start + timedelta(minutes=2)
    )
    b = execute(
        [first, bar(start + timedelta(minutes=1), "120", "90")], start + timedelta(minutes=2)
    )
    assert {
        key: value
        for key, value in a["order_history"][0].items()
        if key not in {"order_id", "position_id"}
    } == {
        key: value
        for key, value in b["order_history"][0].items()
        if key not in {"order_id", "position_id"}
    }
    assert a["balance_history"][1] == {
        **b["balance_history"][1],
        "account_id": a["balance_history"][1]["account_id"],
    }


def test_dsl_runs_only_on_completed_working_timeframe_bars():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [bar(start + timedelta(minutes=i), "100", "101") for i in range(6)]
    source = """def on_bar(bar, state):
    if state.timeframes["5m"].close > state.timeframes["5m"].open and not state.positions:
        createPosition(size=1, direction=LONG)
"""
    account, pair, rules, policy = setup()

    result = run_momentum(
        bars,
        account,
        pair,
        Decimal("1"),
        rules,
        policy,
        start + timedelta(minutes=7),
        True,
        source,
        5,
    )

    assert result["order_history"][0]["created_at"] == (start + timedelta(minutes=5)).isoformat()
    assert result["order_history"][0]["filled_at"] == (start + timedelta(minutes=5)).isoformat()


@pytest.mark.parametrize(
    ("allows_limit_orders", "expected_take_type"),
    [(True, "LIMIT"), (False, "STOP")],
)
def test_dsl_position_protection_uses_stop_first_when_both_levels_trade(
    allows_limit_orders, expected_take_type
):
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        BarData(
            "WIN",
            TimeFrame(TimeUnit.MINUTE, 1),
            start,
            Decimal("100"),
            Decimal("101"),
            Decimal("100"),
            Decimal("101"),
            Decimal("1"),
        ),
        BarData(
            "WIN",
            TimeFrame(TimeUnit.MINUTE, 1),
            start + timedelta(minutes=1),
            Decimal("100"),
            Decimal("106"),
            Decimal("94"),
            Decimal("100"),
            Decimal("1"),
        ),
    ]
    source = """def on_bar(bar, state):
    if bar.close > bar.open and not state.positions:
        createPosition(size=1, direction=LONG, stop=95, take=105)
"""
    account, pair, rules, policy = setup()
    rules = LinearExecutionRules(
        rules.tick_size,
        rules.tick_value,
        rules.margin_per_contract,
        rules.round_trip_fee_per_contract,
        allows_limit_orders,
    )

    result = run_momentum(
        bars,
        account,
        pair,
        Decimal("1"),
        rules,
        policy,
        start + timedelta(minutes=3),
        True,
        source,
    )

    assert result["trades"][0]["reason"] == "stop_loss"
    assert result["trades"][0]["exit_price"] == "95"
    assert result["position_history"][0]["stop_order_type"] == "STOP"
    assert result["position_history"][0]["take_profit_order_type"] == expected_take_type
    assert result["position_history"][-1]["status"] == "CLOSED"


def test_settlement_during_gap_changes_cash_once_before_later_trades():
    first = datetime(2025, 1, 31, 23, 50, tzinfo=timezone.utc)
    later = datetime(2025, 2, 1, 10, tzinfo=timezone.utc)
    bars = [
        bar(first, "100", "110"),
        bar(first + timedelta(minutes=1), "120", "130"),
        bar(first + timedelta(minutes=2), "140", "130"),
        bar(later, "100", "110"),
        bar(later + timedelta(minutes=1), "120", "130"),
        bar(later + timedelta(minutes=2), "150", "140"),
    ]
    result = execute(bars, later + timedelta(hours=1))
    midnight = next(
        row for row in result["balance_history"] if row["timestamp"] == "2025-02-01T00:00:00+00:00"
    )
    assert midnight["cash"] == "2.80"
    assert result["payoff"] == "8.30"
    assert len(result["tax_settlements"]) == 2
    assert result["tax_pending"]["month_net_profit"] == Decimal("5.50")
    assert result["tax_pending"]["projected_monthly_tax"] == Decimal("1.10")


def test_unsupported_and_invalid_inputs_fail():
    account, pair, rules, policy = setup()
    with pytest.raises(ValueError, match="timezone-aware"):
        run_momentum(
            [bar(datetime(2025, 1, 1), "1", "2")],
            account,
            pair,
            Decimal("1"),
            rules,
            policy,
            datetime(2025, 1, 2),
            True,
        )
