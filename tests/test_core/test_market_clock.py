"""Causality and ordering of the market clock."""

import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from backtest.core.market_clock import ScheduledEvent, market_clock
from backtest.models.market_data import BarData, TimeFrame, TimeUnit

if sys.version_info < (3, 9):
    from backports.zoneinfo import ZoneInfo
else:
    from zoneinfo import ZoneInfo


def bar(timestamp, close="101", minutes=4):
    return BarData(
        symbol="WDO$N",
        timeframe=TimeFrame(TimeUnit.MINUTE, minutes),
        timestamp=timestamp,
        open=Decimal("100"),
        high=Decimal("105"),
        low=Decimal("95"),
        close=Decimal(close),
        volume=Decimal("1"),
    )


def test_incomplete_bar_is_not_visible_at_decision_time():
    tz = ZoneInfo("America/Sao_Paulo")
    start = datetime(2025, 1, 2, 9, 24, tzinfo=tz)
    bars = [bar(start), bar(start + timedelta(minutes=4), "104"), bar(start + timedelta(minutes=8))]
    decision = ScheduledEvent(start + timedelta(minutes=6), "decision")
    moments = list(market_clock({(uuid4(), "WDO$N"): bars}, [decision]))
    at_decision = next(i for i, moment in enumerate(moments) if moment.scheduled)
    completed = [item.bar for moment in moments[: at_decision + 1] for item in moment.closes]
    assert completed == [bars[0]]
    assert moments[at_decision].timestamp == decision.timestamp.astimezone(timezone.utc)
    opening = moments[0].opens[0]
    assert opening.price == Decimal("100")
    assert not hasattr(opening, "bar")
    assert not hasattr(opening, "high")
    assert not hasattr(opening, "low")
    assert not hasattr(opening, "close")
    next_open = moments[at_decision + 1]
    assert next_open.timestamp == (start + timedelta(minutes=8)).astimezone(timezone.utc)
    assert [closed.bar for closed in next_open.closes] == [bars[1]]
    assert len(next_open.opens) == 1


def test_future_bar_change_cannot_change_events_before_completion():
    start = datetime(2025, 1, 2, 12, 24, tzinfo=timezone.utc)
    key = (uuid4(), "WDO$N")
    timer = ScheduledEvent(start + timedelta(minutes=6), "decision")
    earlier = [bar(start), bar(start + timedelta(minutes=4), "101")]
    changed = [earlier[0], bar(start + timedelta(minutes=4), "104")]
    first = list(market_clock({key: earlier}, [timer]))
    second = list(market_clock({key: changed}, [timer]))
    assert [event for event in first if event.timestamp <= timer.timestamp] == [
        event for event in second if event.timestamp <= timer.timestamp
    ]
    assert first[-1].closes[0].bar.close != second[-1].closes[0].bar.close


def test_simultaneous_markets_timers_and_gaps_are_batched():
    t = datetime(2025, 1, 2, 12, 0, tzinfo=timezone.utc)
    a, b = (uuid4(), "A"), (uuid4(), "B")
    markets = {a: [bar(t), bar(t + timedelta(minutes=8))], b: [bar(t)]}
    timer = ScheduledEvent(t + timedelta(minutes=4), "evaluate")
    moments = list(market_clock(markets, [timer]))
    at_boundary = next(moment for moment in moments if moment.timestamp == timer.timestamp)
    assert {event.pair_code for event in at_boundary.closes} == {"A", "B"}
    assert at_boundary.scheduled == (timer,)
    assert not at_boundary.opens
    assert next(moment for moment in moments if moment.timestamp == t + timedelta(minutes=8)).opens


def test_boundary_contains_completed_bar_timer_and_new_open_separately():
    t = datetime(2025, 1, 2, 12, 0, tzinfo=timezone.utc)
    key = (uuid4(), "WDO$N")
    first, second = bar(t), bar(t + timedelta(minutes=4), "104")
    timer = ScheduledEvent(t + timedelta(minutes=4), "decision")
    boundary = list(market_clock({key: [first, second]}, [timer]))[1]
    assert [event.bar for event in boundary.closes] == [first]
    assert boundary.scheduled == (timer,)
    assert len(boundary.opens) == 1
    assert boundary.opens[0].price == second.open
    assert not hasattr(boundary.opens[0], "close")


def test_dst_transition_uses_elapsed_time():
    ny = ZoneInfo("America/New_York")
    first = datetime(2024, 3, 10, 1, 59, tzinfo=ny)
    second = datetime(2024, 3, 10, 3, 0, tzinfo=ny)
    events = list(market_clock({(uuid4(), "DST"): [bar(first, minutes=1), bar(second, minutes=1)]}))
    assert events[1].timestamp == datetime(2024, 3, 10, 7, 0, tzinfo=timezone.utc)
    assert len(events[1].closes) == len(events[1].opens) == 1


def test_clock_rejects_naive_overlapping_and_unsupported_bars():
    t = datetime(2025, 1, 2, 12, 0, tzinfo=timezone.utc)
    key = (uuid4(), "WDO$N")
    with pytest.raises(ValueError, match="timezone-aware"):
        list(market_clock({key: [bar(t.replace(tzinfo=None))]}))
    with pytest.raises(ValueError, match="non-overlapping"):
        list(market_clock({key: [bar(t), bar(t + timedelta(minutes=2))]}))
    daily = BarData("WDO$N", TimeFrame(TimeUnit.DAY), t, *[Decimal("100")] * 4)
    with pytest.raises(ValueError, match="minute and hour"):
        list(market_clock({key: [daily]}))
    with pytest.raises(ValueError, match="timezone-aware"):
        list(market_clock({key: [bar(t)]}, [ScheduledEvent(t.replace(tzinfo=None), "timer")]))
