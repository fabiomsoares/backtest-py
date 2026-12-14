"""Tests for causal simulation execution."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, List
from uuid import uuid4

import pytest

from backtest import (
    Algorithm,
    AlgorithmBinding,
    AlgorithmStartState,
    AlgorithmState,
    OneBarMomentumAlgorithm,
    Parameter,
    PositionMode,
    PositionSnapshot,
    SimulationAccount,
    SimulationContext,
    SimulationEngine,
    SimulationResultStore,
    TradingAction,
    TradingActionType,
    TwoCandleLimitAlgorithm,
)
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
from backtest.models.trading_rules import (
    Fee,
    FeeTiming,
    FeeType,
    LeverageType,
    TradingRules,
)


class TimedAlgorithm(Algorithm):
    name = "timed"

    def __init__(self) -> None:
        self.history_lengths: List[int] = []

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        self.history_lengths.append(len(state.history))
        if len(state.history) == 1:
            return (TradingAction(TradingActionType.OPEN, Decimal("1")),)
        if len(state.history) == 3:
            return (
                TradingAction(
                    TradingActionType.CLOSE,
                    Decimal("1"),
                    position_id=state.positions[0].id,
                ),
            )
        return ()


def make_bars(prices: List[str]) -> List[BarData]:
    start = datetime(2025, 1, 1)
    frame = TimeFrame(TimeUnit.MINUTE, 1)
    return [
        BarData(
            symbol="WIN$NBRL",
            timeframe=frame,
            timestamp=start + timedelta(minutes=index),
            open=Decimal(price),
            high=Decimal(price),
            low=Decimal(price),
            close=Decimal(price),
            volume=Decimal("100"),
        )
        for index, price in enumerate(prices)
    ]


def make_context(mode: PositionMode = PositionMode.NETTING) -> SimulationContext:
    brl = Asset("BRL", "Brazilian Real", AssetType.CURRENCY)
    win = Asset("WIN$N", "Mini Ibovespa", AssetType.INDICE)
    pair = TradingPair(
        base_asset=win,
        quote_asset=brl,
        pair_code="WIN$NBRL",
        multiplying_factor=Decimal("0.2"),
    )
    broker = Broker("XP", "XP", "BR")
    agent = TraderAgent("Agent")
    account = Account(
        agent=agent,
        base_asset=brl,
        broker=broker,
        tax_regime=TaxRegime(
            "Withholding",
            withholding_tax_rate=Decimal("0.01"),
        ),
        initial_balance=Decimal("1000"),
    )
    rules = TradingRules(
        broker_id=broker.id,
        pair_code=pair.pair_code,
        leverage_type=LeverageType.FLAT_MARGIN_PER_VOLUME,
        leverage_value=Decimal("155"),
        brokerage_fee=Fee(
            FeeType.FLAT_PER_VOLUME,
            FeeTiming.ON_CLOSE,
            Decimal("0.50"),
        ),
        min_volume=Decimal("1"),
        allows_short=True,
    )
    algorithm = TimedAlgorithm()
    binding = AlgorithmBinding(
        account_id=account.id,
        broker_id=broker.id,
        pair_code=pair.pair_code,
        algorithm=algorithm,
        parameters=(Parameter("volume", Decimal("1")),),
        id="test-binding",
    )
    return SimulationContext(
        accounts=[
            SimulationAccount(
                account,
                Decimal("1000"),
                position_mode=mode,
            )
        ],
        trading_pairs=[pair],
        trading_rules=[rules],
        market_data={(broker.id, pair.pair_code): make_bars(["100", "105", "110"])},
        bindings=[binding],
    )


def test_engine_is_causal_and_applies_close_fee_and_tax() -> None:
    context = make_context()
    result = SimulationEngine(context).run()
    algorithm = context.bindings[0].algorithm

    assert algorithm.history_lengths == [1, 2, 3]
    assert result.payoff == Decimal("1.485")
    assert len(result.trades) == 1
    assert result.trades[0]["gross_pnl"] == "2.0"
    assert result.trades[0]["close_fees"] == "0.50"
    assert Decimal(result.trades[0]["withholding_tax"]) == Decimal("0.015")
    assert not result.stopped_early


def test_algorithm_initialization_does_not_expose_first_or_future_bars() -> None:
    class ObserveInitialization(Algorithm):
        def __init__(self) -> None:
            self.starts = []

        def on_start(self, state: AlgorithmStartState) -> None:
            self.starts.append(state)

    context = make_context()
    algorithm = ObserveInitialization()
    context.bindings = [replace(context.bindings[0], algorithm=algorithm)]
    engine = SimulationEngine(context)
    engine.run()

    key = next(iter(context.market_data))
    context.market_data = {key: make_bars(["200", "210", "220"])}
    engine.run()

    assert len(algorithm.starts) == 2
    for state in algorithm.starts:
        assert isinstance(state, AlgorithmStartState)
        assert state.account.id == context.accounts[0].account_id
        assert state.broker_id == context.bindings[0].broker_id
        assert state.pair == context.trading_pairs[0]
        assert state.balance.cash == Decimal("1000")
        assert state.parameters["binding_id"] == context.bindings[0].id
        assert not hasattr(state, "current_bar")
        assert not hasattr(state, "history")
        assert not hasattr(state, "market_history")
        assert not hasattr(state, "timestamp")
    assert algorithm.starts[0] == algorithm.starts[1]


def test_one_bar_momentum_requires_completed_bars_and_produces_simple_signals() -> None:
    context = make_context()
    binding = context.bindings[0]
    engine = SimulationEngine(context)
    engine._reset()
    bar = replace(
        make_bars(["100"])[0],
        timestamp=datetime(2025, 1, 1, tzinfo=timezone.utc),
        high=Decimal("102"),
        low=Decimal("99"),
        close=Decimal("101"),
    )
    state = engine._algorithm_state(binding, bar)
    algorithm = OneBarMomentumAlgorithm()
    with pytest.raises(ValueError, match="completed bar"):
        tuple(algorithm.on_bar(state))

    completed = replace(state, timestamp=bar.timestamp + timedelta(minutes=1))
    actions = tuple(algorithm.on_bar(completed))
    assert len(actions) == 1
    assert actions[0].action_type == TradingActionType.OPEN
    assert actions[0].side == 1 and actions[0].volume == Decimal("1")
    flat = replace(completed, current_bar=replace(bar, close=bar.open))
    down = replace(completed, current_bar=replace(bar, close=Decimal("99")))
    assert tuple(algorithm.on_bar(flat)) == ()
    assert tuple(algorithm.on_bar(down)) == ()

    position = PositionSnapshot(
        id=uuid4(),
        account_id=binding.account_id,
        broker_id=binding.broker_id,
        pair_code=binding.pair_code,
        algorithm_id=binding.id,
        signed_volume=Decimal("2"),
        entry_price=Decimal("100"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("0.4"),
        stop_loss=None,
        take_profit=None,
    )
    actions = tuple(algorithm.on_bar(replace(completed, positions=(position,))))
    assert len(actions) == 1
    assert actions[0].action_type == TradingActionType.CLOSE
    assert actions[0].volume == Decimal("2") and actions[0].position_id == position.id
    with pytest.raises(ValueError, match="volume"):
        tuple(algorithm.on_bar(replace(flat, parameters={"binding_id": binding.id, "volume": "0"})))


def test_one_bar_momentum_refuses_legacy_start_of_bar_execution() -> None:
    context = make_context()
    binding = replace(context.bindings[0], algorithm=OneBarMomentumAlgorithm())
    context.bindings = [binding]
    key = context.binding_key(binding)
    context.market_data = {
        key: [
            replace(bar, timestamp=bar.timestamp.replace(tzinfo=timezone.utc))
            for bar in context.market_data[key]
        ]
    }
    with pytest.raises(ValueError, match="completed bar"):
        SimulationEngine(context).run()


def test_netting_merges_opposite_actions_and_hedging_keeps_them_separate() -> None:
    class OppositeAlgorithms(Algorithm):
        name = "opposite"

        def __init__(self, side: int) -> None:
            self.side = side

        def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
            if len(state.history) == 1:
                return (TradingAction(TradingActionType.OPEN, Decimal("1"), self.side),)
            return ()

    netting_context = make_context(PositionMode.NETTING)
    base_binding = netting_context.bindings[0]
    netting_context.bindings = [
        AlgorithmBinding(
            base_binding.account_id,
            base_binding.broker_id,
            base_binding.pair_code,
            OppositeAlgorithms(1),
            id="long",
        ),
        AlgorithmBinding(
            base_binding.account_id,
            base_binding.broker_id,
            base_binding.pair_code,
            OppositeAlgorithms(-1),
            id="short",
        ),
    ]
    netting_result = SimulationEngine(netting_context).run()
    assert len(netting_result.trades) == 0 or all(
        trade["volume"] != "0" for trade in netting_result.trades
    )

    hedging_context = make_context(PositionMode.HEDGING)
    base_binding = hedging_context.bindings[0]
    hedging_context.bindings = [
        AlgorithmBinding(
            base_binding.account_id,
            base_binding.broker_id,
            base_binding.pair_code,
            OppositeAlgorithms(1),
            id="long",
        ),
        AlgorithmBinding(
            base_binding.account_id,
            base_binding.broker_id,
            base_binding.pair_code,
            OppositeAlgorithms(-1),
            id="short",
        ),
    ]
    hedging_result = SimulationEngine(hedging_context).run()
    assert len(hedging_result.trades) == 2
    assert {trade["side"] for trade in hedging_result.trades} == {1, -1}


def test_result_store_round_trips_setup(tmp_path) -> None:
    result = SimulationEngine(make_context()).run()
    store = SimulationResultStore(tmp_path / "results.sqlite3")
    store.save(result)

    restored = store.get(result.id)
    assert restored is not None
    assert restored["id"] == str(result.id)
    assert restored["run"]["bindings"][0]["pair_code"] == "WIN$NBRL"
    assert restored["metrics"]["trades"] == 1
    assert restored["context"]["accounts"][0]["position_mode"] == "NETTING"
    assert restored["context"]["trading_rules"][0]["broker_id"]
    assert restored["context"]["market_data"][0]["sha256"]
    assert restored["position_history"] == list(result.position_history)


def test_position_history_tracks_entry_marks_modification_partial_and_final_close() -> None:
    class Lifecycle(Algorithm):
        def on_bar(self, state):
            step = len(state.history)
            if step == 1:
                return (TradingAction(TradingActionType.OPEN, Decimal("2")),)
            position = state.positions[0]
            if step == 2:
                return (
                    TradingAction(
                        TradingActionType.MODIFY,
                        position_id=position.id,
                        stop_loss=Decimal("90"),
                        take_profit=Decimal("150"),
                    ),
                    TradingAction(TradingActionType.CLOSE, Decimal("1"), position_id=position.id),
                )
            return ()

    context = make_context()
    context.bindings = [replace(context.bindings[0], algorithm=Lifecycle())]
    engine = SimulationEngine(context)
    result = engine.run()
    history = result.position_history
    assert [row["status"] for row in history] == [
        "OPEN",
        "MARK_TO_MARKET",
        "MODIFIED",
        "PARTIALLY_CLOSED",
        "MARK_TO_MARKET",
        "MARK_TO_MARKET",
        "CLOSED",
    ]
    assert len({row["position_id"] for row in history}) == 1
    assert Decimal(history[2]["stop_loss"]) == Decimal("90")
    assert Decimal(history[3]["remaining_volume"]) == Decimal("1")
    assert Decimal(history[4]["signed_volume"]) == Decimal("1")
    assert Decimal(history[5]["unrealized_pnl"]) == Decimal("2")
    assert history[-1]["reason"] == "end_of_run"
    assert all(trade["opened_at"] == history[0]["timestamp"] for trade in result.trades)
    second_result = engine.run()
    assert len(second_result.position_history) == len(history)


def test_netting_opposite_action_can_release_fully_reserved_margin() -> None:
    class FlattenAlgorithm(Algorithm):
        name = "flatten"

        def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
            if len(state.history) == 1:
                return (TradingAction(TradingActionType.OPEN, Decimal("1"), 1),)
            if len(state.history) == 2:
                return (TradingAction(TradingActionType.OPEN, Decimal("1"), -1),)
            return ()

    context = make_context()
    context.accounts[0] = SimulationAccount(
        context.accounts[0].account,
        Decimal("155"),
        PositionMode.NETTING,
    )
    binding = context.bindings[0]
    context.bindings = [replace(binding, algorithm=FlattenAlgorithm(), id="flatten")]

    result = SimulationEngine(context).run()
    assert result.metrics["trades"] == 1
    assert result.payoff == Decimal("0.495")


def test_order_is_rejected_when_fill_fee_exceeds_remaining_funds() -> None:
    context = make_context()
    context.accounts[0] = SimulationAccount(
        context.accounts[0].account,
        Decimal("155"),
        PositionMode.NETTING,
    )
    rule = context.trading_rules[0]
    context.trading_rules = [
        replace(
            rule,
            brokerage_fee=Fee(
                FeeType.FLAT_PER_TRADE,
                FeeTiming.ON_FILL,
                Decimal("1"),
            ),
        )
    ]

    try:
        SimulationEngine(context).run()
    except ValueError as error:
        assert "insufficient funds" in str(error)
    else:
        raise AssertionError("the unaffordable fill fee should reject the order")


def test_overnight_fees_are_charged_once_per_period_change() -> None:
    class OpenOnly(Algorithm):
        name = "open-only"

        def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
            if len(state.history) == 1:
                return (TradingAction(TradingActionType.OPEN, Decimal("1")),)
            return ()

    context = make_context()
    first_rule = context.trading_rules[0]
    context.trading_rules = [
        replace(
            first_rule,
            custody_fee=Fee(
                FeeType.FLAT_PER_VOLUME,
                FeeTiming.ON_OVERNIGHT_FILLED,
                Decimal("2"),
            ),
        )
    ]
    bars = make_bars(["100", "100", "100"])
    bars[1] = replace(bars[1], timestamp=bars[1].timestamp + timedelta(days=1))
    bars[2] = replace(bars[2], timestamp=bars[2].timestamp + timedelta(days=1))
    key = next(iter(context.market_data))
    context.market_data = {key: bars}
    context.bindings = [replace(context.bindings[0], algorithm=OpenOnly(), id="open-only")]

    result = SimulationEngine(context).run()
    assert Decimal(result.trades[0]["entry_price"]) == Decimal("100")
    assert result.payoff == Decimal("-2.50")


def two_candle_context(rows, **settings) -> SimulationContext:
    context = make_context()
    bars = [
        replace(
            base,
            open=Decimal(str(row[0])),
            high=Decimal(str(row[1])),
            low=Decimal(str(row[2])),
            close=Decimal(str(row[3])),
        )
        for base, row in zip(make_bars(["100"] * len(rows)), rows)
    ]
    key = next(iter(context.market_data))
    context.market_data = {key: bars}
    context.bindings = [
        replace(
            context.bindings[0],
            algorithm=TwoCandleLimitAlgorithm(),
            parameters=tuple(Parameter(name, value) for name, value in settings.items()),
        )
    ]
    return context


@pytest.mark.parametrize(
    "rows, side, entry, stop, target",
    [
        ([(100, 103, 99, 102), (102, 105, 98, 104), (112, 113, 98, 110)], 1, "99", "89", "109"),
        ([(104, 105, 101, 102), (102, 108, 99, 100), (90, 106, 89, 95)], -1, "105", "115", "95"),
    ],
)
def test_two_candle_limit_signals_fill_next_bar_and_exit_at_target(
    rows, side, entry, stop, target
) -> None:
    context = two_candle_context(rows)
    result = SimulationEngine(context).run()
    submitted, filled = result.order_history[:2]
    assert submitted["status"] == "PENDING"
    assert submitted["side"] == side
    assert Decimal(submitted["limit_price"]) == Decimal(entry)
    assert Decimal(submitted["stop_loss"]) == Decimal(stop)
    assert Decimal(submitted["take_profit"]) == Decimal(target)
    assert submitted["timestamp"] < filled["timestamp"]
    assert filled["bars_waited"] == 1
    assert filled["status"] == "FILLED"
    assert result.trades[0]["reason"] == "take_profit"
    assert Decimal(result.trades[0]["exit_price"]) == Decimal(target)
    assert result.payoff == Decimal("1.485")


def test_limit_order_respects_trading_rule_capability() -> None:
    context = two_candle_context([(100, 103, 99, 102), (102, 105, 98, 104), (112, 113, 98, 110)])
    context.trading_rules = [replace(context.trading_rules[0], allows_limit_orders=False)]

    with pytest.raises(ValueError, match="limit orders are forbidden"):
        SimulationEngine(context).run()


def test_limit_expiry_ignores_later_touches_and_counts_subsequent_candles() -> None:
    context = two_candle_context(
        [
            (100, 103, 99, 102),
            (102, 105, 98, 104),
            (104, 106, 100, 104),
            (104, 106, 100, 104),
            (100, 105, 98, 100),
        ],
        expire_after_bars=2,
    )
    result = SimulationEngine(context).run()
    assert not result.trades
    assert [event["status"] for event in result.order_history] == ["PENDING", "CANCELLED"]
    expired = result.order_history[-1]
    assert expired["reason"] == "expired"
    assert expired["bars_waited"] == 2
    bars = next(iter(context.market_data.values()))
    assert expired["timestamp"] == bars[3].timestamp.isoformat()


def test_limit_can_fill_on_its_last_eligible_candle() -> None:
    context = two_candle_context(
        [(100, 103, 99, 102), (102, 105, 98, 104), (104, 106, 100, 104), (112, 113, 98, 110)],
        expire_after_bars=2,
    )
    result = SimulationEngine(context).run()
    filled = next(event for event in result.order_history if event["status"] == "FILLED")
    assert filled["bars_waited"] == 2
    assert result.trades[0]["reason"] == "take_profit"


@pytest.mark.parametrize("side, limit, next_price", [(1, "95", "90"), (-1, "105", "110")])
def test_limit_gap_gets_open_price_improvement(side, limit, next_price) -> None:
    class LimitOnce(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(
                        TradingActionType.OPEN,
                        Decimal("1"),
                        side,
                        limit_price=Decimal(limit),
                    ),
                )
            return ()

    context = make_context()
    context.market_data = {next(iter(context.market_data)): make_bars(["100", next_price])}
    context.bindings = [replace(context.bindings[0], algorithm=LimitOnce())]
    result = SimulationEngine(context).run()
    assert Decimal(result.trades[0]["entry_price"]) == Decimal(next_price)
    assert result.order_history[1]["status"] == "FILLED"
    assert result.order_history[1]["bars_waited"] == 1


@pytest.mark.parametrize(
    "last_row, expected_reason, exit_price",
    [
        ((104, 115, 88, 110), "stop_loss", "89"),
        ((104, 115, 98, 100), "end_of_run", "100"),
    ],
)
def test_limit_fill_bar_does_not_invent_favorable_intrabar_path(
    last_row, expected_reason, exit_price
) -> None:
    context = two_candle_context([(100, 103, 99, 102), (102, 105, 98, 104), last_row])
    result = SimulationEngine(context).run()
    assert result.trades[0]["reason"] == expected_reason
    assert Decimal(result.trades[0]["exit_price"]) == Decimal(exit_price)


def test_explicit_cancellation_and_fee_are_persisted(tmp_path) -> None:
    class CancelNext(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(TradingActionType.OPEN, Decimal("1"), limit_price=Decimal("90")),
                )
            if state.pending_orders:
                return (
                    TradingAction(TradingActionType.CANCEL, order_id=state.pending_orders[0].id),
                )
            return ()

    context = make_context()
    context.market_data = {next(iter(context.market_data)): make_bars(["100", "100", "80"])}
    context.bindings = [replace(context.bindings[0], algorithm=CancelNext())]
    context.trading_rules = [
        replace(
            context.trading_rules[0],
            brokerage_fee=Fee(FeeType.FLAT_PER_TRADE, FeeTiming.ON_CANCEL, Decimal("2")),
        )
    ]
    result = SimulationEngine(context).run()
    assert not result.trades
    assert result.payoff == Decimal("-2")
    assert result.order_history[-1]["reason"] == "requested"
    store = SimulationResultStore(tmp_path / "limits.sqlite3")
    store.save(result)
    restored = store.get(result.id)
    assert restored is not None
    assert restored["order_history"][-1]["status"] == "CANCELLED"
    assert Decimal(restored["balance_history"][-1]["cash"]) == Decimal("998")


def test_point_size_scales_entry_and_protection_distances() -> None:
    context = two_candle_context(
        [(100, 103, 99, 102), (102, 105, 98, 104)],
        point_size=Decimal("0.1"),
        entry_offset=Decimal("5"),
        stop_loss_points=Decimal("10"),
        take_profit_points=Decimal("20"),
    )
    result = SimulationEngine(context).run()
    submitted = result.order_history[0]
    assert Decimal(submitted["limit_price"]) == Decimal("103.5")
    assert Decimal(submitted["stop_loss"]) == Decimal("102.5")
    assert Decimal(submitted["take_profit"]) == Decimal("105.5")
    assert result.order_history[-1]["reason"] == "end_of_run"
    assert not result.trades


@pytest.mark.parametrize("initial_balance", ["154", "1000"])
def test_pending_fill_checks_margin_and_does_not_double_charge_creation_fees(
    initial_balance,
) -> None:
    class LimitOnce(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(TradingActionType.OPEN, Decimal("1"), limit_price=Decimal("100")),
                )
            return ()

    context = make_context()
    context.market_data = {next(iter(context.market_data)): make_bars(["100", "100", "110"])}
    context.bindings = [replace(context.bindings[0], algorithm=LimitOnce())]
    context.accounts = [replace(context.accounts[0], initial_balance=Decimal(initial_balance))]
    context.trading_rules = [
        replace(
            context.trading_rules[0],
            custody_fee=Fee(FeeType.FLAT_PER_TRADE, FeeTiming.ON_CREATE, Decimal("2")),
            leverage_fee=Fee(FeeType.FLAT_PER_TRADE, FeeTiming.ON_FILL, Decimal("3")),
        )
    ]
    result = SimulationEngine(context).run()
    if initial_balance == "154":
        assert result.order_history[-1]["status"] == "REJECTED"
        assert result.order_history[-1]["reason"] == "insufficient_margin"
        assert result.payoff == Decimal("-2")
        assert not result.trades
    else:
        assert result.order_history[-1]["status"] == "FILLED"
        assert result.payoff == Decimal("-3.5")
        assert Decimal(result.trades[0]["net_pnl"]) == result.payoff


def test_other_market_candles_do_not_age_pending_orders() -> None:
    context = two_candle_context(
        [(100, 103, 99, 102), (102, 105, 98, 104), (104, 106, 100, 104), (104, 106, 100, 104)],
        expire_after_bars=2,
    )
    binding = context.bindings[0]
    other_pair = replace(context.trading_pairs[0], pair_code="OTHERBRL")
    context.trading_pairs.append(other_pair)
    context.trading_rules.append(replace(context.trading_rules[0], pair_code=other_pair.pair_code))
    original_bars = next(iter(context.market_data.values()))
    other_bars = [
        replace(
            original_bars[0],
            symbol=other_pair.pair_code,
            timestamp=original_bars[0].timestamp + timedelta(seconds=30 * index),
        )
        for index in range(8)
    ]
    context.market_data = dict(context.market_data)
    context.market_data[(binding.broker_id, other_pair.pair_code)] = other_bars
    context.bindings.append(
        replace(binding, pair_code=other_pair.pair_code, algorithm=Algorithm(), id="observer")
    )
    result = SimulationEngine(context).run()
    expired = result.order_history[-1]
    assert expired["reason"] == "expired"
    assert expired["bars_waited"] == 2
    assert expired["timestamp"] == original_bars[3].timestamp.isoformat()


def test_mixed_candles_and_dojis_do_not_place_orders() -> None:
    result = SimulationEngine(
        two_candle_context(
            [(100, 103, 99, 102), (102, 103, 100, 101), (101, 103, 100, 102), (102, 103, 101, 102)]
        )
    ).run()
    assert not result.order_history
    assert not result.trades


def test_limit_netting_close_allocates_its_prepaid_fees_to_the_closed_trade() -> None:
    class OpenAndOffset(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(TradingActionType.OPEN, Decimal("1")),
                    TradingAction(
                        TradingActionType.OPEN,
                        Decimal("1"),
                        -1,
                        limit_price=Decimal("105"),
                    ),
                )
            return ()

    context = make_context()
    context.bindings = [replace(context.bindings[0], algorithm=OpenAndOffset())]
    context.trading_rules = [
        replace(
            context.trading_rules[0],
            custody_fee=Fee(FeeType.FLAT_PER_TRADE, FeeTiming.ON_CREATE, Decimal("2")),
        )
    ]
    result = SimulationEngine(context).run()
    assert len(result.trades) == 1
    assert result.payoff == Decimal("-3.5")
    assert Decimal(result.trades[0]["net_pnl"]) == result.payoff
    assert result.order_history[-1]["status"] == "FILLED"


def test_netting_increase_replaces_protection_and_crossed_stop_executes_immediately() -> None:
    class Increase(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(TradingActionType.OPEN, Decimal("1"), stop_loss=Decimal("90")),
                )
            if len(state.history) == 2:
                return (
                    TradingAction(TradingActionType.OPEN, Decimal("2"), stop_loss=Decimal("106")),
                )
            return ()

    context = make_context()
    context.bindings = [replace(context.bindings[0], algorithm=Increase())]
    result = SimulationEngine(context).run()
    trade = result.trades[0]
    assert trade["reason"] == "stop_loss"
    assert Decimal(trade["volume"]) == 3
    assert Decimal(trade["entry_price"]) == Decimal(310) / 3
    assert Decimal(trade["exit_price"]) == 105


def test_netting_increase_without_protection_clears_previous_levels() -> None:
    class Increase(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(
                        TradingActionType.OPEN,
                        Decimal("1"),
                        stop_loss=Decimal("90"),
                        take_profit=Decimal("150"),
                    ),
                )
            if len(state.history) == 2:
                return (TradingAction(TradingActionType.OPEN, Decimal("1")),)
            return ()

    context = make_context()
    context.market_data = {next(iter(context.market_data)): make_bars(["100", "105", "80"])}
    context.bindings = [replace(context.bindings[0], algorithm=Increase())]
    result = SimulationEngine(context).run()
    assert len(result.trades) == 1
    assert result.trades[0]["reason"] == "end_of_run"
    assert Decimal(result.trades[0]["volume"]) == 2


def test_hedging_split_merge_and_offset_preserve_accounting() -> None:
    class ManagePositions(Algorithm):
        def on_bar(self, state):
            n = len(state.history)
            if n == 1:
                return (TradingAction(TradingActionType.OPEN, Decimal("2")),)
            if n == 2:
                return (
                    TradingAction(
                        TradingActionType.SPLIT, Decimal("1"), position_id=state.positions[0].id
                    ),
                )
            if n == 3:
                return (
                    TradingAction(
                        TradingActionType.MERGE,
                        position_id=state.positions[0].id,
                        other_position_id=state.positions[1].id,
                    ),
                )
            if n == 4:
                return (TradingAction(TradingActionType.OPEN, Decimal("1"), -1),)
            if n == 5:
                return (
                    TradingAction(
                        TradingActionType.MERGE,
                        position_id=state.positions[0].id,
                        other_position_id=state.positions[1].id,
                    ),
                )
            return ()

    context = make_context(PositionMode.HEDGING)
    context.market_data = {
        next(iter(context.market_data)): make_bars(["100", "100", "100", "110", "120"])
    }
    context.bindings = [replace(context.bindings[0], algorithm=ManagePositions())]
    result = SimulationEngine(context).run()
    assert [trade["reason"] for trade in result.trades] == ["merge", "merge", "end_of_run"]
    assert [Decimal(trade["gross_pnl"]) for trade in result.trades] == [
        Decimal("4"),
        Decimal("-2"),
        Decimal("4"),
    ]
    assert sum(Decimal(trade["close_fees"]) for trade in result.trades) == Decimal("1.50")
    assert (
        len({row["position_id"] for row in result.position_history if row["status"] == "SPLIT"})
        == 1
    )


def test_split_allocates_prepaid_entry_fees_without_charging_twice() -> None:
    class Split(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (TradingAction(TradingActionType.OPEN, Decimal("2")),)
            if len(state.history) == 2:
                return (
                    TradingAction(
                        TradingActionType.SPLIT, Decimal("1"), position_id=state.positions[0].id
                    ),
                )
            return ()

    context = make_context(PositionMode.HEDGING)
    context.market_data = {next(iter(context.market_data)): make_bars(["100", "100", "100"])}
    context.bindings = [replace(context.bindings[0], algorithm=Split())]
    context.trading_rules = [
        replace(
            context.trading_rules[0],
            custody_fee=Fee(FeeType.FLAT_PER_TRADE, FeeTiming.ON_CREATE, Decimal("2")),
        )
    ]
    result = SimulationEngine(context).run()
    assert [Decimal(trade["open_fees"]) for trade in result.trades] == [Decimal("1"), Decimal("1")]
    assert result.payoff == Decimal("-3")
    assert sum(Decimal(trade["net_pnl"]) for trade in result.trades) == result.payoff


def test_netting_reversal_accounts_for_realized_profit_before_margin_check() -> None:
    class Reverse(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (TradingAction(TradingActionType.OPEN, Decimal("1")),)
            if len(state.history) == 2:
                return (TradingAction(TradingActionType.OPEN, Decimal("2"), -1),)
            return ()

    context = make_context()
    context.accounts[0] = replace(context.accounts[0], initial_balance=Decimal("155"))
    context.market_data = {next(iter(context.market_data)): make_bars(["100", "105"])}
    context.bindings = [replace(context.bindings[0], algorithm=Reverse())]
    result = SimulationEngine(context).run()
    assert len(result.trades) == 2
    assert [trade["side"] for trade in result.trades] == [1, -1]
    assert Decimal(result.trades[0]["gross_pnl"]) == Decimal("1")


def test_partial_cancel_keeps_remaining_order_and_allocates_creation_fee() -> None:
    class PartialCancel(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(TradingActionType.OPEN, Decimal("2"), limit_price=Decimal("90")),
                )
            if len(state.history) == 2:
                return (
                    TradingAction(
                        TradingActionType.CANCEL, Decimal("1"), order_id=state.pending_orders[0].id
                    ),
                )
            return ()

    context = make_context()
    context.market_data = {next(iter(context.market_data)): make_bars(["100", "100", "90"])}
    context.bindings = [replace(context.bindings[0], algorithm=PartialCancel())]
    context.trading_rules = [
        replace(
            context.trading_rules[0],
            custody_fee=Fee(FeeType.FLAT_PER_TRADE, FeeTiming.ON_CREATE, Decimal("2")),
        )
    ]
    result = SimulationEngine(context).run()
    assert [row["status"] for row in result.order_history] == [
        "PENDING",
        "PARTIALLY_CANCELLED",
        "FILLED",
    ]
    assert Decimal(result.trades[0]["volume"]) == 1
    assert Decimal(result.trades[0]["open_fees"]) == 1


def test_rejected_close_does_not_mutate_positions_or_cash() -> None:
    context = make_context(PositionMode.HEDGING)
    engine = SimulationEngine(context)
    engine._reset()
    binding = context.bindings[0]
    bar = next(iter(context.market_data.values()))[0]
    engine._open_position(
        binding, TradingAction(TradingActionType.OPEN, Decimal("1")), bar, bar.timestamp
    )
    account = engine._accounts[binding.account_id]
    before_cash = account.cash
    with pytest.raises(ValueError, match="exceeds"):
        engine._close_position(
            binding, TradingAction(TradingActionType.CLOSE, Decimal("2")), bar.close, bar.timestamp
        )
    assert len(account.positions) == 1
    assert account.positions[0].signed_volume == 1
    assert account.cash == before_cash and not engine._trades


def test_invalid_position_actions_and_overcancellation_are_rejected_without_mutation() -> None:
    identifier = uuid4()
    with pytest.raises(ValueError, match="finite"):
        TradingAction(TradingActionType.OPEN, Decimal("NaN"))
    with pytest.raises(ValueError, match="distinct"):
        TradingAction(TradingActionType.MERGE, position_id=identifier, other_position_id=identifier)

    context = make_context(PositionMode.HEDGING)
    engine = SimulationEngine(context)
    engine._reset()
    binding = context.bindings[0]
    timestamp = next(iter(context.market_data.values()))[0].timestamp
    engine._submit_limit_order(
        binding,
        TradingAction(TradingActionType.OPEN, Decimal("2"), limit_price=Decimal("90")),
        timestamp,
    )
    order = engine._pending_orders[0]
    cash = engine._accounts[binding.account_id].cash
    with pytest.raises(ValueError, match="exceeds"):
        engine._cancel_order(order, timestamp, "requested", Decimal("3"))
    assert engine._pending_orders == [order]
    assert order.action.volume == Decimal("2")
    assert engine._accounts[binding.account_id].cash == cash


def test_zero_volume_close_closes_all_matching_hedged_positions() -> None:
    class OpenAndClose(Algorithm):
        def on_bar(self, state):
            if len(state.history) == 1:
                return (
                    TradingAction(TradingActionType.OPEN, Decimal("1")),
                    TradingAction(TradingActionType.OPEN, Decimal("2"), -1),
                )
            if len(state.history) == 2:
                return (TradingAction(TradingActionType.CLOSE),)
            return ()

    context = make_context(PositionMode.HEDGING)
    context.bindings = [replace(context.bindings[0], algorithm=OpenAndClose())]
    result = SimulationEngine(context).run()
    assert [Decimal(t["volume"]) for t in result.trades] == [Decimal("1"), Decimal("2")]
    assert all(t["reason"] == "signal" for t in result.trades)
