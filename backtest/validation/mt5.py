"""Compare the momentum example with independently exported MT5 tester records."""

import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

from backtest.models.market_data import BarData


def _read_csv(path: Path, fields: Sequence[str]) -> List[Dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or not set(fields).issubset(reader.fieldnames):
            raise ValueError("{} must contain columns {}".format(path, ", ".join(fields)))
        return list(reader)


def _time(value: str, server_utc_offset_minutes: int) -> datetime:
    parsed = datetime.strptime(value, "%Y.%m.%d %H:%M:%S")
    return parsed.replace(tzinfo=timezone(timedelta(minutes=server_utc_offset_minutes))).astimezone(
        timezone.utc
    )


def compare_mt5(
    bars: Sequence[BarData],
    result: Mapping[str, Any],
    bars_csv: Path,
    deals_csv: Path,
    server_utc_offset_minutes: int,
    price_tolerance: Decimal = Decimal("0"),
    pnl_tolerance: Decimal = Decimal("0.01"),
    time_tolerance_seconds: int = 0,
) -> Dict[str, Any]:
    """Compare exact M5 coverage and ordered market fills/closed gross P&L.

    MT5 bar prices are broker chart prices and its deals execute bid/ask. A
    mismatch is reported rather than silently attributed to spread or ticks.
    """
    if price_tolerance < 0 or pnl_tolerance < 0 or time_tolerance_seconds < 0:
        raise ValueError("comparison tolerances must be nonnegative")
    mt_bars = _read_csv(bars_csv, ("time", "open", "high", "low", "close"))
    mt_deals = _read_csv(
        deals_csv, ("time", "entry", "side", "volume", "price", "profit", "commission", "swap")
    )
    errors: List[str] = []
    if not bars:
        raise ValueError("Python market data must not be empty")
    if not mt_deals:
        errors.append("MT5 export contains no deals; execution has not been validated")
    if len(mt_bars) != len(bars):
        errors.append("M5 bar count: Python {} != MT5 {}".format(len(bars), len(mt_bars)))
    for index, (bar, row) in enumerate(zip(bars, mt_bars)):
        if bar.timestamp.astimezone(timezone.utc) != _time(row["time"], server_utc_offset_minutes):
            errors.append("bar {} timestamp differs".format(index))
        for field in ("open", "high", "low", "close"):
            if abs(getattr(bar, field) - Decimal(row[field])) > price_tolerance:
                errors.append("bar {} {} differs".format(index, field))

    fills = [
        row
        for row in result["order_history"]
        if row["status"] == "filled" and row["action"] in ("OPEN", "CLOSE")
    ]
    unsupported = [row["entry"] for row in mt_deals if row["entry"] not in ("IN", "OUT")]
    if unsupported:
        errors.append("unsupported MT5 deal entry types: {}".format(", ".join(unsupported)))
    if len(fills) != len(mt_deals):
        errors.append("fill count: Python {} != MT5 {}".format(len(fills), len(mt_deals)))
    for index, (fill, deal) in enumerate(zip(fills, mt_deals)):
        expected_entry = "IN" if fill["action"] == "OPEN" else "OUT"
        expected_side = "BUY" if expected_entry == "IN" else "SELL"
        if (deal["entry"], deal["side"]) != (expected_entry, expected_side):
            errors.append("fill {} entry/side differs".format(index))
        when = datetime.fromisoformat(fill["filled_at"]).astimezone(timezone.utc)
        if (
            abs((when - _time(deal["time"], server_utc_offset_minutes)).total_seconds())
            > time_tolerance_seconds
        ):
            errors.append("fill {} timestamp differs".format(index))
        if Decimal(fill["size"]) != Decimal(deal["volume"]):
            errors.append("fill {} volume differs".format(index))
        if abs(Decimal(fill["price"]) - Decimal(deal["price"])) > price_tolerance:
            errors.append("fill {} price differs".format(index))

    mt_closed = [row for row in mt_deals if row["entry"] == "OUT"]
    trades = result["trades"]
    if len(trades) != len(mt_closed):
        errors.append("closed trade count: Python {} != MT5 {}".format(len(trades), len(mt_closed)))
    for index, (trade, deal) in enumerate(zip(trades, mt_closed)):
        if abs(Decimal(trade["gross_pnl"]) - Decimal(deal["profit"])) > pnl_tolerance:
            errors.append("closed trade {} gross P&L differs".format(index))
    return {
        "matched": not errors,
        "bar_count_python": len(bars),
        "bar_count_mt5": len(mt_bars),
        "fill_count_python": len(fills),
        "deal_count_mt5": len(mt_deals),
        "mt5_gross_pnl": sum((Decimal(row["profit"]) for row in mt_deals), Decimal("0")),
        "python_gross_pnl": sum((Decimal(row["gross_pnl"]) for row in trades), Decimal("0")),
        "mt5_commission": sum((Decimal(row["commission"]) for row in mt_deals), Decimal("0")),
        "mt5_swap": sum((Decimal(row["swap"]) for row in mt_deals), Decimal("0")),
        "errors": errors,
    }
