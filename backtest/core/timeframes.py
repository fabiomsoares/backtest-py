"""Incremental aggregation of completed lower-timeframe bars."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Optional

from backtest.core.market_clock import bar_completed_at
from backtest.models.market_data import BarData, TimeFrame, TimeUnit


class TimeframeAggregator:
    def __init__(self, minutes: int) -> None:
        if minutes <= 0:
            raise ValueError("timeframe must be a positive number of minutes")
        self.minutes = minutes
        self.timeframe = TimeFrame(TimeUnit.MINUTE, minutes)
        self.completed: List[BarData] = []
        self._start: Optional[datetime] = None
        self._last_end: Optional[datetime] = None
        self._contiguous = True
        self._symbol = ""
        self._open = self._high = self._low = self._close = Decimal("0")
        self._volume = Decimal("0")

    def add(self, bar: BarData) -> Optional[BarData]:
        if bar.timeframe.unit != TimeUnit.MINUTE or self.minutes % bar.timeframe.multiplier:
            raise ValueError("target timeframe must be a multiple of the source minute bars")
        if bar.timestamp.tzinfo is None or bar.timestamp.utcoffset() is None:
            raise ValueError("bar timestamps must be timezone-aware")
        start = bar.timestamp.astimezone(timezone.utc)
        end = bar_completed_at(bar).astimezone(timezone.utc)
        if self._last_end is not None and start < self._last_end:
            raise ValueError("bars must be supplied chronologically and without overlap")
        gap = self._last_end is not None and start != self._last_end
        duration = timedelta(minutes=self.minutes)
        epoch_minutes = int(start.timestamp() // 60)
        bucket_minute = epoch_minutes - epoch_minutes % self.minutes
        bucket = datetime.fromtimestamp(bucket_minute * 60, timezone.utc)
        if self._start is not None and bucket < self._start:
            raise ValueError("bars must be supplied chronologically")
        if self._start != bucket:
            if self._start is not None:
                self._discard()
            self._start = bucket
            self._symbol = bar.symbol
            self._contiguous = start == bucket
            self._open = bar.open
            self._high = bar.high
            self._low = bar.low
            self._volume = Decimal("0")
        else:
            if gap:
                self._contiguous = False
            self._high = max(self._high, bar.high)
            self._low = min(self._low, bar.low)
        self._close = bar.close
        self._volume += bar.volume
        self._last_end = end
        boundary = bucket + duration
        if end >= boundary:
            if end == boundary and self._contiguous:
                return self._finish()
            self._discard()
        return None

    @property
    def partial(self) -> Optional[BarData]:
        if self._start is None:
            return None
        return self._bar()

    def _finish(self) -> BarData:
        bar = self._bar()
        self.completed.append(bar)
        self._start = None
        return bar

    def _discard(self) -> None:
        self._start = None
        self._contiguous = True

    def _bar(self) -> BarData:
        if self._start is None:
            raise RuntimeError("no aggregate bar is open")
        return BarData(
            symbol=self._symbol,
            timeframe=self.timeframe,
            timestamp=self._start,
            open=self._open,
            high=self._high,
            low=self._low,
            close=self._close,
            volume=self._volume,
        )
