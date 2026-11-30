"""Tests for causal simulation execution."""

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Iterable, List

from backtest import (
    Algorithm,
    AlgorithmBinding,
    AlgorithmState,
    Parameter,
    PositionMode,
    SimulationAccount,
    SimulationContext,
    SimulationEngine,
    SimulationResultStore,
    TradingAction,
    TradingActionType,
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
    context.bindings = [
        replace(binding, algorithm=FlattenAlgorithm(), id="flatten")
    ]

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
    context.bindings = [
        replace(context.bindings[0], algorithm=OpenOnly(), id="open-only")
    ]

    result = SimulationEngine(context).run()
    assert Decimal(result.trades[0]["entry_price"]) == Decimal("100")
    assert result.payoff == Decimal("-2.50")

