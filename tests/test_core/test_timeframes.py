from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from backtest.core.timeframes import TimeframeAggregator
from backtest.models.market_data import BarData, TimeFrame, TimeUnit


def minute_bar(minute, *, open_price, high, low, close, volume=1):
    return BarData(
        "TEST",
        TimeFrame(TimeUnit.MINUTE, 1),
        datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minute),
        Decimal(str(open_price)),
        Decimal(str(high)),
        Decimal(str(low)),
        Decimal(str(close)),
        Decimal(str(volume)),
    )


def test_m1_bars_aggregate_into_completed_m5_bar():
    aggregator = TimeframeAggregator(5)
    completed = [
        aggregator.add(
            minute_bar(
                minute,
                open_price=100 + minute,
                high=102 + minute,
                low=99 + minute,
                close=101 + minute,
            )
        )
        for minute in range(5)
    ]

    assert completed[:-1] == [None] * 4
    result = completed[-1]
    assert result is not None
    assert result.symbol == "TEST"
    assert result.timeframe == TimeFrame(TimeUnit.MINUTE, 5)
    assert result.timestamp == datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert (result.open, result.high, result.low, result.close, result.volume) == (
        Decimal("100"),
        Decimal("106"),
        Decimal("99"),
        Decimal("105"),
        Decimal("5"),
    )
    assert aggregator.completed == [result]
    assert aggregator.partial is None


def test_partial_aggregate_contains_only_completed_source_bars():
    aggregator = TimeframeAggregator(5)
    for minute in range(2):
        assert (
            aggregator.add(
                minute_bar(
                    minute,
                    open_price=100 + minute,
                    high=102 + minute,
                    low=99 + minute,
                    close=101 + minute,
                )
            )
            is None
        )

    partial = aggregator.partial
    assert partial is not None
    assert partial.close == Decimal("102")
    assert partial.volume == Decimal("2")
    assert not aggregator.completed


def test_gap_discards_incomplete_aggregate_and_resumes_at_next_boundary():
    aggregator = TimeframeAggregator(5)
    for minute in (0, 1, 5, 6, 7, 8, 9):
        completed = aggregator.add(
            minute_bar(
                minute,
                open_price=100 + minute,
                high=102 + minute,
                low=99 + minute,
                close=101 + minute,
            )
        )

    assert completed is not None
    assert len(aggregator.completed) == 1
    assert aggregator.completed[0].timestamp == datetime(2025, 1, 1, 0, 5, tzinfo=timezone.utc)


def test_aggregator_rejects_out_of_order_bars():
    aggregator = TimeframeAggregator(5)
    aggregator.add(minute_bar(1, open_price=101, high=103, low=100, close=102))

    with pytest.raises(ValueError, match="chronologically"):
        aggregator.add(minute_bar(0, open_price=100, high=102, low=99, close=101))
