"""Chronological market events without exposing an unfinished bar."""

import heapq
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Dict, Iterable, Iterator, List, Mapping, Sequence, Tuple, Union
from uuid import UUID

from backtest.models.market_data import BarData, TimeFrame, TimeUnit

MarketKey = Tuple[UUID, str]
BarCursor = Tuple[MarketKey, int]


@dataclass(frozen=True)
class BarOpen:
    broker_id: UUID
    pair_code: str
    symbol: str
    timeframe: TimeFrame
    timestamp: datetime
    price: Decimal


@dataclass(frozen=True)
class BarClose:
    broker_id: UUID
    pair_code: str
    timestamp: datetime
    bar: BarData


@dataclass(frozen=True)
class ScheduledEvent:
    timestamp: datetime
    key: str


@dataclass(frozen=True)
class ClockMoment:
    timestamp: datetime
    closes: Tuple[BarClose, ...]
    scheduled: Tuple[ScheduledEvent, ...]
    opens: Tuple[BarOpen, ...]


def _utc(timestamp: datetime) -> datetime:
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("market clock timestamps must be timezone-aware")
    return timestamp.astimezone(timezone.utc)


def _duration(timeframe: TimeFrame) -> timedelta:
    if timeframe.unit == TimeUnit.MINUTE:
        return timedelta(minutes=timeframe.multiplier)
    if timeframe.unit == TimeUnit.HOUR:
        return timedelta(hours=timeframe.multiplier)
    raise ValueError("market clock supports minute and hour bars only")


def bar_completed_at(bar: BarData) -> datetime:
    """Return the UTC completion time of a supported bar."""
    return _utc(bar.timestamp) + _duration(bar.timeframe)


def market_clock(
    market_data: Mapping[MarketKey, Sequence[BarData]],
    scheduled: Iterable[ScheduledEvent] = (),
) -> Iterator[ClockMoment]:
    """Yield UTC moments with completed bars, timers and opens in that order.

    A bar's high, low and close are exposed only in its close event. Timers at
    a bar boundary follow all closes and precede all opens at that instant.
    """
    if not market_data:
        raise ValueError("market clock requires market data")
    bars_by_market: Dict[MarketKey, Sequence[BarData]] = {}
    for key, bars in market_data.items():
        if not bars:
            raise ValueError("market clock requires at least one bar per market")
        previous_end = None
        timeframe = bars[0].timeframe
        duration = _duration(timeframe)
        for bar in bars:
            start = _utc(bar.timestamp)
            if bar.timeframe != timeframe:
                raise ValueError("a market stream must use one timeframe")
            if previous_end is not None and start < previous_end:
                raise ValueError("market bars must be chronological and non-overlapping")
            previous_end = start + duration
        bars_by_market[key] = bars

    heap: List[Tuple[datetime, int, str, str, int, Union[BarClose, ScheduledEvent, BarCursor]]] = []
    sequence = 0

    def push(
        timestamp: datetime,
        priority: int,
        broker: str,
        pair: str,
        value: Union[BarClose, ScheduledEvent, BarCursor],
    ) -> None:
        nonlocal sequence
        sequence += 1
        heapq.heappush(heap, (_utc(timestamp), priority, broker, pair, sequence, value))

    for key, bars in bars_by_market.items():
        push(bars[0].timestamp, 2, str(key[0]), key[1], (key, 0))
    for timer in scheduled:
        if not timer.key:
            raise ValueError("scheduled event key must not be empty")
        push(timer.timestamp, 1, "", timer.key, ScheduledEvent(_utc(timer.timestamp), timer.key))

    while heap:
        timestamp = heap[0][0]
        closes: List[BarClose] = []
        timers: List[ScheduledEvent] = []
        opens: List[BarOpen] = []
        while heap and heap[0][0] == timestamp:
            _, priority, _, _, _, value = heapq.heappop(heap)
            if priority == 0:
                if not isinstance(value, BarClose):
                    raise RuntimeError("invalid bar close event")
                closes.append(value)
            elif priority == 1:
                if not isinstance(value, ScheduledEvent):
                    raise RuntimeError("invalid scheduled event")
                timers.append(value)
            else:
                if not isinstance(value, tuple):
                    raise RuntimeError("invalid bar open event")
                key, index = value
                bar = bars_by_market[key][index]
                opens.append(
                    BarOpen(key[0], key[1], bar.symbol, bar.timeframe, timestamp, bar.open)
                )
                end = bar_completed_at(bar)
                push(end, 0, str(key[0]), key[1], BarClose(key[0], key[1], end, bar))
                if index + 1 < len(bars_by_market[key]):
                    next_bar = bars_by_market[key][index + 1]
                    push(next_bar.timestamp, 2, str(key[0]), key[1], (key, index + 1))
        yield ClockMoment(timestamp, tuple(closes), tuple(timers), tuple(opens))
