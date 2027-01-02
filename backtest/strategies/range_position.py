"""Completed-candle analogue of RangePositionEA 1.30."""

from dataclasses import dataclass, replace
from datetime import date, datetime, time, tzinfo
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any, Iterable, Mapping, Optional, Sequence

from backtest.models.market_data import BarData
from backtest.models.simulation import (
    ActionType,
    Algorithm,
    AlgorithmStartState,
    AlgorithmState,
    TradingAction,
    PositionMode,
)


@dataclass(frozen=True)
class RangePositionSettings:
    lookback: int = 130
    threshold: Decimal = Decimal("0.8")
    cross_only: bool = False
    countertrend: bool = False
    start: time = time(9, 30)
    end: time = time(17)
    hard_close: time = time(17, 30)
    max_positions: int = 1
    max_volume: Decimal = Decimal("1")
    max_entries: int = 5
    max_losses: int = 1
    max_wins: int = 2
    volume: Decimal = Decimal("1")
    stop_points: Decimal = Decimal("300")
    take_points: Decimal = Decimal("200")
    point_size: Decimal = Decimal("1")
    tick_size: Decimal = Decimal("5")
    correct_stops: bool = True

    def __post_init__(self) -> None:
        for name in ("lookback", "max_positions", "max_entries", "max_losses", "max_wins"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError("{} must be a nonnegative integer".format(name))
        if self.lookback == 0:
            raise ValueError("lookback must be positive")
        for name in (
            "threshold",
            "max_volume",
            "volume",
            "stop_points",
            "take_points",
            "point_size",
            "tick_size",
        ):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise ValueError("{} must be a nonnegative finite Decimal".format(name))
        if self.threshold <= 0:  # Above 1 requires a close beyond the channel, as in the EA.
            raise ValueError("threshold must be positive")
        if min(self.volume, self.point_size, self.tick_size) <= 0:
            raise ValueError("volume, point_size and tick_size must be positive")
        for name in ("start", "end", "hard_close"):
            value = getattr(self, name)
            if (
                not isinstance(value, time)
                or value.tzinfo is not None
                or value.second
                or value.microsecond
            ):
                raise ValueError("{} must be a naive minute-resolution time".format(name))
        for name in ("cross_only", "countertrend", "correct_stops"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError("{} must be boolean".format(name))


def range_score(history: Sequence[BarData], lookback: int) -> Optional[Decimal]:
    """Score the last completed candle against the preceding N candles."""
    if lookback <= 0:
        raise ValueError("lookback must be positive")
    if len(history) < lookback + 1:
        return None
    reference = history[-lookback - 1 : -1]
    high = max(bar.high for bar in reference)
    low = min(bar.low for bar in reference)
    if high <= low or low <= 0 or history[-1].close <= 0:
        return None
    return 2 * (history[-1].close - low) / (high - low) - 1


class RangePositionAlgorithm(Algorithm):
    """Use independent M15 history with the causal runner's M1 open/fill hooks."""

    name = "range-position"
    cancel_pending_on_fill = False

    def __init__(self, timezone: tzinfo, settings: Optional[RangePositionSettings] = None) -> None:
        if not isinstance(timezone, tzinfo):
            raise ValueError("timezone must be a tzinfo")
        self.timezone = timezone
        self.settings = settings or RangePositionSettings()
        self._reset()

    def _reset(self) -> None:
        self.day: Optional[date] = None
        self.hard_closed_day: Optional[date] = None
        self.entries = self.wins = self.losses = 0
        self.diagnostics = []

    def on_start(self, state: AlgorithmStartState) -> None:
        self._reset()

    def _day(self, timestamp: datetime) -> time:
        local = timestamp.astimezone(self.timezone)
        if local.date() != self.day:
            self.day = local.date()
            self.entries = self.wins = self.losses = 0
        return local.time().replace(tzinfo=None)

    def on_market_open(self, state: AlgorithmState) -> Iterable[TradingAction]:
        clock = self._day(state.timestamp)
        if clock < self.settings.hard_close or self.hard_closed_day == self.day:
            return ()
        if not state.positions:
            self.hard_closed_day = self.day
            return ()
        return tuple(
            TradingAction(
                ActionType.CLOSE, position_id=position.id, metadata={"reason": "hard_close"}
            )
            for position in state.positions
        )

    def on_order_filled(self, record: Mapping[str, Any]) -> None:
        self._day(datetime.fromisoformat(record["filled_at"]))
        if record["action"] == "OPEN":
            self.entries += 1
        elif record["action"] == "CLOSE" and record.get("reason") == "hard_close":
            self.hard_closed_day = self.day

    def on_trade_closed(self, record: Mapping[str, Any]) -> None:
        self._day(datetime.fromisoformat(record["timestamp"]))
        net = Decimal(record["net_pnl"])
        self.wins += int(net > Decimal("0.00000001"))
        self.losses += int(net < Decimal("-0.00000001"))

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        s = self.settings
        clock = self._day(state.timestamp)
        score = range_score(state.history, s.lookback)
        previous = range_score(state.history[:-1], s.lookback)
        side = 0
        if score is not None:
            if score >= s.threshold and (
                not s.cross_only or previous is not None and previous < s.threshold
            ):
                side = 1
            elif score <= -s.threshold and (
                not s.cross_only or previous is not None and previous > -s.threshold
            ):
                side = -1
        if s.countertrend:
            side = -side
        self.diagnostics.append(
            {
                "timestamp": state.timestamp.isoformat(),
                "evaluated": state.current_bar.timestamp.isoformat(),
                "score": None if score is None else str(score),
                "previous_score": None if previous is None else str(previous),
                "side": side,
                "entries": self.entries,
                "wins": self.wins,
                "losses": self.losses,
            }
        )
        inside = (
            s.start <= clock < s.end
            if s.start < s.end
            else clock >= s.start or clock < s.end if s.start > s.end else True
        )
        if not side or not inside or (s.start < s.end and clock >= s.hard_close):
            return ()
        if state.pending_orders:
            return ()
        hedging = (
            state.parameters.get("position_mode", PositionMode.NETTING) == PositionMode.HEDGING
        )
        if hedging and s.max_positions > 0 and len(state.positions) >= s.max_positions:
            return ()
        volume = sum((abs(p.signed_volume) for p in state.positions), Decimal("0"))
        if (s.max_volume > 0 and volume + s.volume > s.max_volume) or (
            not hedging and s.max_volume == 0 and state.positions
        ):
            return ()
        if not hedging and any(p.signed_volume * side < 0 for p in state.positions):
            return ()
        for count, limit in (
            (self.entries, s.max_entries),
            (self.wins, s.max_wins),
            (self.losses, s.max_losses),
        ):
            if limit > 0 and count >= limit:
                return ()
        return (TradingAction(ActionType.OPEN, volume=s.volume, side=side),)

    def _protection(self, action: TradingAction, price: Decimal) -> TradingAction:
        s = self.settings

        def level(distance: Decimal, stop: bool) -> Optional[Decimal]:
            if distance == 0:
                return None
            direction = -action.side if stop else action.side
            raw = price + direction * distance * s.point_size
            rounding = ROUND_FLOOR if direction < 0 else ROUND_CEILING
            return (raw / s.tick_size).to_integral_value(rounding=rounding) * s.tick_size

        return replace(
            action, stop_loss=level(s.stop_points, True), take_profit=level(s.take_points, False)
        )

    def prepare_order(self, action: TradingAction, open_price: Decimal) -> TradingAction:
        return self._protection(action, open_price)

    def prepare_fill(self, action: TradingAction, fill_price: Decimal) -> TradingAction:
        return self._protection(action, fill_price) if self.settings.correct_stops else action
