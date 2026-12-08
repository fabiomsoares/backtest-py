"""Run a bounded SMA or two-candle limit backtest for WIN$NBRL parquet data.

Expected parquet fields are datetime/open/high/low/close/volume. ``datetime``
may also be a timestamp index.
"""

import argparse
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

from backtest import (
    Algorithm,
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
    TimeFrame,
    TwoCandleLimitAlgorithm,
)
from backtest.data.parquet import load_parquet_bars
from backtest.models.financial_entities import Account, AssetType, TaxRegime
from backtest.models.market_data import TimeUnit
from backtest.models.trading_rules import (
    Fee,
    FeeTiming,
    FeeType,
    LeverageType,
)
from backtest.visualization.reports import generate_simulation_html_report


def load_bars(
    path: str,
    max_bars: Optional[int] = 1000,
    *,
    bar_minutes: int = 1,
    timestamp_column: Optional[str] = None,
) -> List[BarData]:
    return load_parquet_bars(
        path,
        symbol="WIN$NBRL",
        max_bars=max_bars,
        timeframe=TimeFrame(TimeUnit.MINUTE, bar_minutes),
        timestamp_column=timestamp_column,
    )


def make_context(
    data_path: str,
    fast: int,
    slow: int,
    *,
    max_bars: Optional[int] = 1000,
    strategy: str = "sma",
    entry_offset: Decimal = Decimal("5"),
    stop_loss_points: Decimal = Decimal("10"),
    take_profit_points: Decimal = Decimal("10"),
    point_size: Decimal = Decimal("1"),
    expire_after_bars: int = 3,
    volume: Decimal = Decimal("1"),
    bar_minutes: int = 1,
    timestamp_column: Optional[str] = None,
) -> SimulationContext:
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
    if strategy not in ("sma", "two-candle-limit"):
        raise ValueError("unknown strategy: {}".format(strategy))
    parameters = [Parameter("volume", volume)]
    if strategy == "sma":
        algorithm: Algorithm = SimpleMovingAverageAlgorithm(fast, slow)
        parameters.extend((Parameter("fast_window", fast), Parameter("slow_window", slow)))
    else:
        algorithm = TwoCandleLimitAlgorithm()
        parameters.extend(
            (
                Parameter("entry_offset", entry_offset),
                Parameter("stop_loss_points", stop_loss_points),
                Parameter("take_profit_points", take_profit_points),
                Parameter("point_size", point_size),
                Parameter("expire_after_bars", expire_after_bars),
            )
        )
    binding = AlgorithmBinding(
        account_id=account.id,
        broker_id=broker.id,
        pair_code=pair.pair_code,
        algorithm=algorithm,
        parameters=tuple(parameters),
        id="xp-win-{}".format(strategy),
    )
    bars = load_bars(
        data_path, max_bars=max_bars, bar_minutes=bar_minutes,
        timestamp_column=timestamp_column,
    )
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
    parser.add_argument("--strategy", choices=("sma", "two-candle-limit"), default="sma")
    parser.add_argument(
        "--max-bars",
        type=int,
        default=1000,
        help="Read at most N rows (default: 1000); 0 explicitly enables a full run",
    )
    parser.add_argument("--fast", type=int, default=10)
    parser.add_argument("--slow", type=int, default=30)
    parser.add_argument("--entry-offset", type=Decimal, default=Decimal("5"))
    parser.add_argument("--stop-loss-points", type=Decimal, default=Decimal("10"))
    parser.add_argument("--take-profit-points", type=Decimal, default=Decimal("10"))
    parser.add_argument(
        "--point-size",
        type=Decimal,
        default=Decimal("1"),
        help="Price per point/pip (1 for WIN points, e.g. 0.0001 for FX pips)",
    )
    parser.add_argument("--expire-after-bars", type=int, default=3)
    parser.add_argument("--volume", type=Decimal, default=Decimal("1"))
    parser.add_argument("--bar-minutes", type=int, default=1, help="Input bar duration in minutes")
    parser.add_argument("--timestamp-column", help="Explicit Parquet timestamp column")
    parser.add_argument("--database", default="data/backtest_results.sqlite3")
    parser.add_argument(
        "--html",
        type=Path,
        help="Standalone HTML report (default: database path with .html extension)",
    )
    args = parser.parse_args()
    html_path = args.html or Path(args.database).with_suffix(".html")
    if html_path.resolve() in (Path(args.database).resolve(), Path(args.data).resolve()):
        parser.error("--html must not overwrite the database or input parquet")
    if args.max_bars < 0:
        parser.error("--max-bars cannot be negative")
    if args.bar_minutes <= 0:
        parser.error("--bar-minutes must be positive")
    if args.expire_after_bars <= 0:
        parser.error("--expire-after-bars must be positive")
    positive = (args.stop_loss_points, args.take_profit_points, args.point_size, args.volume)
    if any(not value.is_finite() or value <= 0 for value in positive):
        parser.error("SL/TP distances, point size and volume must be finite and positive")
    if not args.entry_offset.is_finite() or args.entry_offset < 0:
        parser.error("--entry-offset must be finite and nonnegative")
    if not Path(args.data).is_file():
        raise SystemExit("data file does not exist: {}".format(args.data))
    context = make_context(
        args.data,
        args.fast,
        args.slow,
        max_bars=args.max_bars or None,
        strategy=args.strategy,
        entry_offset=args.entry_offset,
        stop_loss_points=args.stop_loss_points,
        take_profit_points=args.take_profit_points,
        point_size=args.point_size,
        expire_after_bars=args.expire_after_bars,
        volume=args.volume,
        bar_minutes=args.bar_minutes,
        timestamp_column=args.timestamp_column,
    )
    print(
        "Loaded {} bars ({})".format(
            sum(len(bars) for bars in context.market_data.values()),
            "unlimited" if args.max_bars == 0 else "limit {}".format(args.max_bars),
        )
    )
    result = SimulationEngine(context).run()
    SimulationResultStore(args.database).save(result)
    generate_simulation_html_report(result, html_path)
    for key, value in result.metrics.items():
        print("{}: {}".format(key, value))
    print("saved result {} to {}".format(result.id, args.database))
    print("HTML report: {}".format(html_path.resolve()))


if __name__ == "__main__":
    main()
