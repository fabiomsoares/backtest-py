"""Scripted lifecycle examples using a small, unmodified historical bar window."""

from datetime import timedelta
from decimal import Decimal
from typing import List, Sequence, Tuple

from backtest.models.market_data import BarData, TimeUnit
from backtest.models.simulation import PositionMode


def lifecycle_window(bars: Sequence[BarData]) -> Tuple[BarData, ...]:
    """Find twelve consecutive M5 bars with distinct closes for a scripted example."""
    for start in range(len(bars) - 11):
        window = tuple(bars[start : start + 12])
        if any(
            bar.timeframe.unit != TimeUnit.MINUTE or bar.timeframe.multiplier != 5 for bar in window
        ):
            continue
        if any(
            b.timestamp - a.timestamp != timedelta(minutes=5) for a, b in zip(window, window[1:])
        ):
            continue
        if len({bar.close for bar in window}) != len(window):
            continue
        if min(bar.low for bar in window) <= Decimal("1000"):
            continue
        return window
    raise ValueError("need twelve consecutive M5 bars with distinct closes above 1000")


def lifecycle_source(bars: Sequence[BarData], mode: PositionMode) -> str:
    """Generate an intentionally scripted, non-predictive action sequence."""
    if len(bars) != 12 or len({bar.close for bar in bars}) != 12:
        raise ValueError("lifecycle source requires twelve bars with distinct closes")
    if mode not in (PositionMode.NETTING, PositionMode.HEDGING):
        raise ValueError("invalid position mode")
    low = min(bar.low for bar in bars) - Decimal("1000")
    high = max(bar.high for bar in bars) + Decimal("1000")
    target = high + Decimal("1000")
    pending = low / Decimal("2")
    common = {
        0: "createPosition(size=2, direction=LONG, stop={}, take={})".format(low, target),
        3: "createPosition(size=2, direction=LONG, price={}, limit=LIMIT)".format(pending),
        4: "cancelOrder(orderId=state.pending_orders[0].id, size=1)",
        5: "cancelOrder(orderId=state.pending_orders[0].id, size=0)",
        9: "createPosition(size=1, direction=LONG, price={}, limit=LIMIT, stop={}, take={})".format(
            high, low, target
        ),
        10: "closePosition(positionId=state.positions[0].id, size=1)",
    }
    if mode == PositionMode.HEDGING:
        common.update(
            {
                1: "splitPosition(positionId=state.positions[0].id, size=1)",
                2: "mergePositions(positionId=state.positions[0].id, otherPositionId=state.positions[1].id)",
                6: "createPosition(size=1, direction=SHORT)",
                7: "mergePositions(positionId=state.positions[0].id, otherPositionId=state.positions[1].id)",
                8: "closePosition(positionId=state.positions[0].id, size=1)",
            }
        )
    else:
        common.update(
            {
                1: "createPosition(size=1, direction=LONG)",
                2: "createPosition(size=1, direction=SHORT)",
                6: "createPosition(size=3, direction=SHORT)",
                7: "closePosition(positionId=state.positions[0].id, size=1)",
            }
        )
    lines: List[str] = ["def on_bar(bar, state):"]
    for index, command in sorted(common.items()):
        lines += ["    if bar.close == {}:".format(bars[index].close), "        " + command]
    return "\n".join(lines) + "\n"


def expected_gross(
    bars: Sequence[BarData], mode: PositionMode, tick_size: Decimal, tick_value: Decimal
) -> Decimal:
    """Calculate the scripted case's gross P&L directly from execution opens."""
    if len(bars) != 12:
        raise ValueError("expected twelve bars")
    price = [bar.open for bar in bars]
    multiplier = tick_value / tick_size
    if mode == PositionMode.HEDGING:
        points = (price[8] - price[1]) + (price[7] - price[8]) + (price[9] - price[1])
    elif mode == PositionMode.NETTING:
        average = (price[1] * 2 + price[2]) / 3
        points = (price[3] - average) + 2 * (price[7] - average) + price[7] - price[8]
    else:
        raise ValueError("invalid position mode")
    return (points + price[11] - price[10]) * multiplier
