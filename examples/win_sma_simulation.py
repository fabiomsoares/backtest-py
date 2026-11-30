"""Run a causal SMA backtest for WIN$NBRL parquet market data.

Expected parquet fields are datetime/open/high/low/close/volume. ``datetime``
may also be a timestamp index.
"""

import argparse
from decimal import Decimal
from pathlib import Path
from typing import List

import pandas as pd

from backtest import (
    AlgorithmBinding,
    Asset,
    BarData,
    Broker,
    Parameter,
    PositionMode,
    SimpleMovingAverageAlgorithm,
    SimulationAccount,
    SimulationContext,
    SimulationEngine,
    SimulationResultStore,
    TraderAgent,
    TradingPair,
    TradingRules,
)
from backtest.models.financial_entities import Account, AssetType, TaxRegime
from backtest.models.market_data import TimeFrame, TimeUnit
from backtest.models.trading_rules import (
    Fee,
    FeeTiming,
    FeeType,
    LeverageType,
)


def load_bars(path: str) -> List[BarData]:
    frame = pd.read_parquet(path)
    frame.columns = [str(column).lower() for column in frame.columns]
    if not isinstance(frame.index, pd.DatetimeIndex):
        time_column = next(
            (
                column
                for column in ("datetime", "timestamp", "date", "time")
                if column in frame.columns
            ),
            None,
        )
        if time_column is None:
            raise ValueError("parquet needs a datetime index or datetime column")
        frame = frame.set_index(time_column)
    frame.index = pd.to_datetime(frame.index)
    required = {"open", "high", "low", "close"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError("parquet missing columns: {}".format(sorted(missing)))
    frame = frame.sort_index()
    timeframe = TimeFrame(unit=TimeUnit.MINUTE, multiplier=1)
    return [
        BarData(
            symbol="WIN$NBRL",
            timeframe=timeframe,
            timestamp=timestamp.to_pydatetime(),
            open=Decimal(str(row.open)),
            high=Decimal(str(row.high)),
            low=Decimal(str(row.low)),
            close=Decimal(str(row.close)),
            volume=Decimal(str(row.get("volume", 0))),
        )
        for timestamp, row in frame.iterrows()
    ]


def make_context(data_path: str, fast: int, slow: int) -> SimulationContext:
    brl = Asset("BRL", "Brazilian Real", AssetType.CURRENCY, Decimal("0.01"))
    win = Asset("WIN$N", "Mini Ibovespa Index", AssetType.INDICE, Decimal("1"))
    pair = TradingPair(
        base_asset=win,
        quote_asset=brl,
        pair_code="WIN$NBRL",
        multiplying_factor=Decimal("0.2"),
    )
    broker = Broker("XP Inc", "XP", land="BR")
    agent = TraderAgent("Simulation Trader")
    taxes = TaxRegime("Brazilian day trade", withholding_tax_rate=Decimal("0.01"))
    account = Account(
        agent=agent,
        base_asset=brl,
        broker=broker,
        tax_regime=taxes,
        initial_balance=Decimal("100000"),
    )
    rules = TradingRules(
        broker_id=broker.id,
        pair_code=pair.pair_code,
        leverage_type=LeverageType.FLAT_MARGIN_PER_VOLUME,
        leverage_value=Decimal("155"),
        brokerage_fee=Fee(
            fee_type=FeeType.FLAT_PER_VOLUME,
            fee_timing=FeeTiming.ON_CLOSE,
            amount=Decimal("0.50"),
        ),
        min_volume=Decimal("1"),
        allows_short=True,
    )
    binding = AlgorithmBinding(
        account_id=account.id,
        broker_id=broker.id,
        pair_code=pair.pair_code,
        algorithm=SimpleMovingAverageAlgorithm(fast, slow),
        parameters=(
            Parameter("fast_window", fast),
            Parameter("slow_window", slow),
            Parameter("volume", Decimal("1")),
        ),
        id="xp-win-sma",
    )
    bars = load_bars(data_path)
    return SimulationContext(
        accounts=[
            SimulationAccount(
                account=account,
                initial_balance=account.initial_balance,
                position_mode=PositionMode.NETTING,
            )
        ],
        trading_pairs=[pair],
        trading_rules=[rules],
        market_data={(broker.id, pair.pair_code): bars},
        bindings=[binding],
        stop_on_negative_balance=True,
        periods_per_year=252 * 420,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("data", help="Path to a WIN$N parquet file")
    parser.add_argument("--fast", type=int, default=10)
    parser.add_argument("--slow", type=int, default=30)
    parser.add_argument("--database", default="data/backtest_results.sqlite3")
    args = parser.parse_args()
    if not Path(args.data).is_file():
        raise SystemExit("data file does not exist: {}".format(args.data))
    result = SimulationEngine(make_context(args.data, args.fast, args.slow)).run()
    SimulationResultStore(args.database).save(result)
    for key, value in result.metrics.items():
        print("{}: {}".format(key, value))
    print("saved result {} to {}".format(result.id, args.database))


if __name__ == "__main__":
    main()
