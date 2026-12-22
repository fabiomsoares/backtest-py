from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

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
from backtest.models.simulation import ActionType, Algorithm, PositionMode, TradingAction
from backtest.strategies.parity_momentum import ParityMomentumAlgorithm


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


def test_exit_at_day_boundary_settles_earlier_profit_once():
    start = datetime(2025, 1, 2, 23, 56, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "102"),
        bar(start + timedelta(minutes=2), "110", "103"),
        BarData(
            "WIN",
            TimeFrame(TimeUnit.MINUTE, 1),
            start + timedelta(minutes=3),
            Decimal("100"),
            Decimal("100"),
            Decimal("94"),
            Decimal("95"),
            Decimal("1"),
        ),
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=1, direction=LONG)
    if bar.close == 102:
        closePosition(positionId=state.positions[0].id, size=1)
    if bar.close == 103:
        createPosition(size=1, direction=LONG, stop=95)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=4), True, source
    )
    assert len(result["trades"]) == 2
    assert len(result["tax_settlements"]) == 1
    assert result["tax_settlements"][0]["withholding"] == Decimal("0.02")
    assert result["tax_pending"]["day_net_profit"] == Decimal("-1.50")


def test_position_history_marks_previous_close_before_next_open_fill():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "110"),
        bar(start + timedelta(minutes=1), "120", "130"),
        bar(start + timedelta(minutes=2), "140", "150"),
    ]

    result = execute(bars, start + timedelta(minutes=3))
    history = [row for row in result["position_history"] if row["status"] != "PENDING"]

    assert [row["status"] for row in history] == ["OPEN", "OPEN", "CLOSED"]
    assert [row["timestamp"] for row in history] == [
        (start + timedelta(minutes=1)).isoformat(),
        (start + timedelta(minutes=2)).isoformat(),
        (start + timedelta(minutes=2)).isoformat(),
    ]
    assert [row["current_price"] for row in history] == ["120", "130", "140"]
    assert history[1]["unrealized_pnl"] == "2"
    assert len({row["position_id"] for row in history}) == 1
    pending = result["position_history"][0]
    assert pending["status"] == "PENDING"
    assert pending["position_id"] == history[0]["position_id"]
    close_order = next(row for row in result["order_history"] if row["status"] == "filled"
                       and row["action"] == "CLOSE")
    assert close_order["position_id"] == history[0]["position_id"]
    assert close_order["reason"] == "algorithm"
    assert close_order["direction"] == -1
    assert close_order["price"] == "140"


@pytest.mark.parametrize(
    ("timestamp", "opening", "closing", "expected_side", "is_limit"),
    [
        ("2026-12-01T12:00:00+00:00", "100", "99", -1, False),
        ("2026-12-02T13:00:00+00:00", "100", "101", 1, True),
        ("2026-12-01T12:00:00+00:00", "100", "101", None, None),
        ("2026-12-02T13:00:00+00:00", "100", "100", None, None),
    ],
)
def test_parity_strategy_uses_local_day_hour_and_completed_candle(
    timestamp, opening, closing, expected_side, is_limit
):
    strategy = ParityMomentumAlgorithm(
        timezone(timedelta(hours=-3)), Decimal("10"), Decimal("5"), Decimal("15")
    )
    state = SimpleNamespace(
        timestamp=datetime.fromisoformat(timestamp),
        current_bar=SimpleNamespace(open=Decimal(opening), close=Decimal(closing)),
        positions=(),
        parameters={"volume": Decimal("1")},
    )
    actions = tuple(strategy.on_bar(state))
    if expected_side is None:
        assert actions == ()
    else:
        assert actions[0].side == expected_side
        assert actions[0].metadata["parity_limit"] is is_limit
        state.positions = (object(),)
        assert tuple(strategy.on_bar(state)) == ()


def test_parity_limit_orders_cancel_others_and_choose_stop_on_ambiguous_bar():
    start = datetime(2026, 12, 2, 10, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "101"),
        BarData(
            "WIN", TimeFrame(TimeUnit.MINUTE, 1), start + timedelta(minutes=2),
            Decimal("100"), Decimal("110"), Decimal("80"), Decimal("105"), Decimal("1"),
        ),
    ]
    strategy = ParityMomentumAlgorithm(timezone.utc, Decimal("10"), Decimal("5"), Decimal("15"))
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=3), True,
        custom_algorithm=strategy, execution_policy=strategy,
    )
    first, second = result["order_history"][:2]
    assert first["limit_price"] == "90" and first["status"] == "filled"
    assert second["status"] == "cancelled" and second["reason"] == "position_opened"
    cancelled = [row for row in result["position_history"]
                 if row["position_id"] == second["position_id"]]
    assert [row["status"] for row in cancelled] == ["PENDING", "PENDING", "CANCELLED"]
    assert cancelled[-1]["reason"] == "position_opened"
    assert cancelled[-1]["timestamp"] == second["cancelled_at"]
    assert len(result["trades"]) == 1
    assert result["trades"][0]["entry_price"] == "90"
    assert result["trades"][0]["exit_price"] == "85"
    assert result["trades"][0]["reason"] == "stop_loss"
    close = next(row for row in result["order_history"] if row["action"] == "CLOSE")
    assert (close["reason"], close["order_type"], close["price"], close["direction"]) == (
        "stop_loss", "STOP", "85", -1
    )
    assert close["position_id"] == first["position_id"]


def test_parity_market_fill_cancels_pending_and_protection_uses_actual_open():
    start = datetime(2026, 12, 2, 10, 58, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "101"),
        bar(start + timedelta(minutes=2), "105", "105"),
    ]
    strategy = ParityMomentumAlgorithm(timezone.utc, Decimal("10"), Decimal("5"), Decimal("15"))
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=3), True,
        custom_algorithm=strategy, execution_policy=strategy,
    )
    limit_order, market_order = result["order_history"][:2]
    assert limit_order["limit_price"] == "90" and limit_order["status"] == "cancelled"
    assert market_order["status"] == "filled" and market_order["price"] == "105"
    assert result["open_position"]["stop_loss"] == Decimal("100")
    assert result["open_position"]["take_profit"] == Decimal("120")


@pytest.mark.parametrize("outcome", ["pending", "requested", "expired"])
def test_unfilled_position_lifecycle_records_cancellation_or_pending(outcome):
    class LimitOnce(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(
                        ActionType.OPEN, Decimal("1"), limit_price=Decimal("90"),
                        expires_after_bars=1 if outcome == "expired" else None,
                    ),
                )
            if outcome == "requested" and state.pending_orders:
                return (TradingAction(ActionType.CANCEL, order_id=state.pending_orders[0].id),)
            return ()

    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [bar(start + timedelta(minutes=i), "100", "100") for i in range(3)]
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=3), True,
        custom_algorithm=LimitOnce(),
    )
    order = result["order_history"][0]
    lifecycle = [row for row in result["position_history"] if row["position_id"] == order["position_id"]]
    assert lifecycle[0]["status"] == "PENDING"
    if outcome == "pending":
        assert lifecycle[-1]["status"] == "PENDING"
        assert order["status"] == "pending"
    else:
        assert lifecycle[-1]["status"] == "CANCELLED"
        assert lifecycle[-1]["reason"] == outcome
        assert lifecycle[-1]["timestamp"] == order["cancelled_at"]
        if outcome == "requested":
            cancel = next(row for row in result["order_history"] if row["action"] == "CANCEL")
            assert cancel["target_order_id"] == order["order_id"]
            assert cancel["position_id"] == order["position_id"]
    assert result["trades"] == []


@pytest.mark.parametrize("allows_limit, order_type", [(True, "LIMIT"), (False, "STOP")])
def test_take_profit_close_order_records_execution(allows_limit, order_type):
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "106"),
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=1, direction=LONG, take=105)
"""
    account, pair, rules, policy = setup()
    rules = LinearExecutionRules(
        rules.tick_size, rules.tick_value, rules.margin_per_contract,
        rules.round_trip_fee_per_contract, allows_limit,
    )
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=2), True, source
    )
    close = next(order for order in result["order_history"] if order["action"] == "CLOSE")
    trade = result["trades"][0]
    assert (close["reason"], close["order_type"], close["price"]) == ("take_profit", order_type, "105")
    assert close["position_id"] == trade["position_id"]
    assert close["filled_at"] == trade["timestamp"]


def test_parity_m15_signal_uses_next_m1_open_and_gap_fill_for_protection():
    start = datetime(2026, 12, 1, 12, 45, tzinfo=timezone.utc)
    bars = [bar(start + timedelta(minutes=i), "100", "99") for i in range(15)]
    bars.extend(
        [
            bar(start + timedelta(minutes=15), "100", "100"),
            bar(start + timedelta(minutes=16), "115", "114"),
        ]
    )
    strategy = ParityMomentumAlgorithm(
        timezone(timedelta(hours=-3)), Decimal("10"), Decimal("5"), Decimal("15")
    )
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=17), True,
        working_timeframe_minutes=15, custom_algorithm=strategy, execution_policy=strategy,
    )
    order = result["order_history"][0]
    assert order["created_at"] == "2026-12-01T13:00:00+00:00"
    assert order["limit_price"] == "110" and order["price"] == "115"
    assert order["filled_at"] == "2026-12-01T13:01:00+00:00"
    assert result["open_position"]["stop_loss"] == Decimal("120")
    assert result["open_position"]["take_profit"] == Decimal("100")


def test_position_history_records_one_open_when_next_bar_follows_gap():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [bar(start, "100", "110"), bar(start + timedelta(minutes=3), "120", "130")]

    result = execute(bars, start + timedelta(minutes=4))
    history = [row for row in result["position_history"] if row["status"] != "PENDING"]

    assert [(row["timestamp"], row["status"], row["current_price"]) for row in history] == [
        ((start + timedelta(minutes=3)).isoformat(), "OPEN", "120"),
        ((start + timedelta(minutes=4)).isoformat(), "OPEN", "130"),
    ]


def test_zero_balance_rejects_margin_unless_negative_allowed():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [bar(start, "100", "110"), bar(start + timedelta(minutes=1), "120", "130")]
    result = execute(bars, start + timedelta(minutes=2), allow_negative=False)
    assert result["order_history"][0]["status"] == "rejected_insufficient_margin"
    assert [row["status"] for row in result["position_history"]][:2] == ["PENDING", "REJECTED"]
    assert result["position_history"][1]["reason"] == "insufficient_margin"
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


def test_netting_increase_and_reverse_realize_quantity_at_next_open():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start + timedelta(minutes=i), opening, close)
        for i, (opening, close) in enumerate(
            [("100", "101"), ("110", "102"), ("120", "103"), ("130", "104")]
        )
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=2, direction=LONG)
    if bar.close == 102:
        createPosition(size=1, direction=LONG)
    if bar.close == 103:
        createPosition(size=4, direction=SHORT)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=4), True, source
    )
    trade = result["trades"][0]
    assert Decimal(trade["volume"]) == 3
    assert Decimal(trade["entry_price"]) == Decimal(340) / 3
    assert Decimal(trade["exit_price"]) == 130
    assert Decimal(trade["close_fees"]) == Decimal("1.50")
    assert result["open_position"]["side"] == -1
    assert Decimal(result["open_position"]["volume"]) == 1
    assert result["open_position"]["entry_price"] == Decimal("130")
    increase = result["order_history"][1]
    pending = next(
        row for row in result["position_history"]
        if row.get("order_id") == increase["order_id"] and row["status"] == "PENDING"
    )
    merged = next(
        row for row in result["position_history"]
        if row["position_id"] == pending["position_id"] and row["status"] == "FILLED"
    )
    assert merged["filled_position_id"] == increase["position_id"] == trade["position_id"]
    assert result["order_history"][2]["position_id"] == result["open_position"]["id"]


def test_hedging_split_and_opposite_merge_realize_both_sides():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start + timedelta(minutes=i), opening, close)
        for i, (opening, close) in enumerate(
            [
                ("100", "101"),
                ("110", "102"),
                ("110", "103"),
                ("120", "104"),
                ("120", "105"),
                ("130", "106"),
            ]
        )
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=2, direction=LONG)
    if bar.close == 102:
        splitPosition(positionId=state.positions[0].id, size=1)
    if bar.close == 103:
        createPosition(size=1, direction=SHORT)
    if bar.close == 104:
        mergePositions(positionId=state.positions[0].id, otherPositionId=state.positions[1].id)
    if bar.close == 105:
        mergePositions(positionId=state.positions[0].id, otherPositionId=state.positions[1].id)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars,
        account,
        pair,
        Decimal("1"),
        rules,
        policy,
        start + timedelta(minutes=6),
        True,
        source,
        position_mode=PositionMode.HEDGING,
    )
    assert [trade["reason"] for trade in result["trades"]] == ["merge", "merge"]
    assert [Decimal(trade["gross_pnl"]) for trade in result["trades"]] == [
        Decimal("4"),
        Decimal("-2"),
    ]
    assert sum(Decimal(trade["close_fees"]) for trade in result["trades"]) == Decimal("1")
    assert len(result["open_positions"]) == 1
    assert Decimal(result["open_position"]["volume"]) == 1
    assert result["open_position"]["entry_price"] == Decimal("110")


def test_pending_limit_partial_cancel_and_intrabar_stop_are_causal():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "102"),
        BarData(
            "WIN",
            TimeFrame(TimeUnit.MINUTE, 1),
            start + timedelta(minutes=2),
            Decimal("100"),
            Decimal("110"),
            Decimal("84"),
            Decimal("100"),
            Decimal("1"),
        ),
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=2, direction=LONG, price=90, limit=LIMIT, stop=85, take=105)
    if bar.close == 102:
        cancelOrder(orderId=state.pending_orders[0].id, size=1)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=3), True, source
    )
    assert result["order_history"][0]["status"] == "filled"
    assert result["order_history"][1]["remaining_volume"] == "1"
    history = [row for row in result["position_history"]
               if row["position_id"] == result["order_history"][0]["position_id"]]
    assert "PARTIALLY_CANCELLED" in [row["status"] for row in history]
    assert next(row for row in history if row["status"] == "PARTIALLY_CANCELLED")[
        "cancelled_volume"
    ] == "1"
    assert result["trades"][0]["reason"] == "stop_loss"
    assert Decimal(result["trades"][0]["volume"]) == 1
    assert Decimal(result["trades"][0]["entry_price"]) == 90
    assert Decimal(result["trades"][0]["exit_price"]) == 85


@pytest.mark.parametrize(
    ("opening", "high", "low", "close", "entry"),
    [("100", "110", "89", "92", "90"), ("85", "90", "84", "88", "85")],
)
def test_limit_price_improvement_and_no_pre_fill_intrabar_take(opening, high, low, close, entry):
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        BarData(
            "WIN",
            TimeFrame(TimeUnit.MINUTE, 1),
            start + timedelta(minutes=1),
            Decimal(opening),
            Decimal(high),
            Decimal(low),
            Decimal(close),
            Decimal("1"),
        ),
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=1, direction=LONG, price=90, limit=LIMIT, stop=80, take=95)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=2), True, source
    )
    assert result["trades"] == []
    assert result["open_position"]["entry_price"] == Decimal(entry)


def test_netting_increase_executes_crossed_new_protection_at_open():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "102"),
        bar(start + timedelta(minutes=2), "100", "103"),
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=1, direction=LONG, stop=90)
    if bar.close == 102:
        createPosition(size=1, direction=LONG, stop=105)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=3), True, source
    )
    assert result["trades"][0]["reason"] == "stop_loss"
    assert Decimal(result["trades"][0]["exit_price"]) == 100
    assert Decimal(result["trades"][0]["volume"]) == 2
    assert result["open_positions"] == []


def test_netting_increase_without_protection_clears_previous_stop():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "102"),
        bar(start + timedelta(minutes=2), "100", "103"),
        bar(start + timedelta(minutes=3), "80", "80"),
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=1, direction=LONG, stop=90)
    if bar.close == 102:
        createPosition(size=1, direction=LONG)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars, account, pair, Decimal("1"), rules, policy, start + timedelta(minutes=4), True, source
    )
    assert result["trades"] == []
    assert result["open_position"]["stop_loss"] is None
    assert Decimal(result["open_position"]["volume"]) == 2


def test_hedged_same_direction_merge_weights_price_and_inherits_last_protection():
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start, "100", "101"),
        bar(start + timedelta(minutes=1), "100", "102"),
        bar(start + timedelta(minutes=2), "110", "103"),
        bar(start + timedelta(minutes=3), "110", "104"),
    ]
    source = """def on_bar(bar, state):
    if bar.close == 101:
        createPosition(size=2, direction=LONG, stop=90)
    if bar.close == 102:
        createPosition(size=1, direction=LONG, stop=80)
    if bar.close == 103:
        mergePositions(positionId=state.positions[0].id, otherPositionId=state.positions[1].id)
"""
    account, pair, rules, policy = setup()
    result = run_momentum(
        bars,
        account,
        pair,
        Decimal("1"),
        rules,
        policy,
        start + timedelta(minutes=4),
        True,
        source,
        position_mode=PositionMode.HEDGING,
    )
    assert len(result["open_positions"]) == 1
    position = result["open_position"]
    assert Decimal(position["volume"]) == 3
    assert position["entry_price"] == Decimal(310) / 3
    assert position["stop_loss"] == Decimal("80")
    assert result["trades"] == []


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
    opened = next(row for row in result["position_history"] if row["status"] == "OPEN")
    assert opened["stop_order_type"] == "STOP"
    assert opened["take_profit_order_type"] == expected_take_type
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
