"""Trusted algorithm catalogue and their configuration schemas."""

from datetime import time
from decimal import Decimal
from typing import Dict, Type

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SMAParameters(Parameters):
    fast_window: int = Field(default=10, ge=1, title="Fast window")
    slow_window: int = Field(default=30, ge=2, title="Slow window")
    volume: Decimal = Field(default=Decimal("1"), gt=0, allow_inf_nan=False, title="Volume")

    @model_validator(mode="after")
    def validate_windows(self) -> "SMAParameters":
        if self.fast_window >= self.slow_window:
            raise ValueError("fast window must be smaller than slow window")
        return self


class TwoCandleParameters(Parameters):
    entry_offset: Decimal = Field(default=Decimal("5"), ge=0, allow_inf_nan=False)
    stop_loss_points: Decimal = Field(default=Decimal("10"), gt=0, allow_inf_nan=False)
    take_profit_points: Decimal = Field(default=Decimal("10"), gt=0, allow_inf_nan=False)
    point_size: Decimal = Field(default=Decimal("1"), gt=0, allow_inf_nan=False)
    volume: Decimal = Field(default=Decimal("1"), gt=0, allow_inf_nan=False)
    expire_after_bars: int = Field(default=3, ge=1)


class OneBarMomentumParameters(Parameters):
    """Buy after an up bar and close after the following bar completes.

    Market actions execute at the next available bar open.
    """

    volume: Decimal = Field(default=Decimal("1"), gt=0, allow_inf_nan=False, title="Volume")


class ConsecutiveLimitParameters(Parameters):
    opening_time: time = time(9, 30)
    closing_time: time = time(17)
    hard_close_time: time = time(17, 30)
    consecutive_bars: int = Field(default=2, ge=1, le=10000)
    entry_offset: Decimal = Field(default=Decimal("5"), ge=0, allow_inf_nan=False)
    channel_points: Decimal = Field(default=Decimal("200"), gt=0, allow_inf_nan=False)
    risk_reward: Decimal = Field(default=Decimal("2"), gt=0, allow_inf_nan=False)
    volume: Decimal = Field(default=Decimal("1"), gt=0, allow_inf_nan=False)
    max_positions: int = Field(ge=1)
    max_daily_losses: int = Field(ge=1)
    max_daily_wins: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_times(self) -> "ConsecutiveLimitParameters":
        times = (self.opening_time, self.closing_time, self.hard_close_time)
        if any(value.tzinfo is not None for value in times):
            raise ValueError("session times must not contain timezone offsets")
        if not self.opening_time < self.closing_time <= self.hard_close_time:
            raise ValueError("session times must satisfy opening < closing <= hard close")
        return self


class DailyOpenComparisonParameters(Parameters):
    """At decision time, compare the last completed close with the day's first open.

    Buy above or sell below at the first available bar open at or after the decision.
    The position is closed at the first available bar open at or after hard close.
    No trade is made on equality. This algorithm has no stop loss or take profit.
    """

    entry_time: time = Field(default=time(9, 30), title="Decision time")
    hard_close_time: time = Field(default=time(17, 30), title="Hard-close time")
    volume: Decimal = Field(default=Decimal("1"), gt=0, allow_inf_nan=False, title="Volume")

    @model_validator(mode="after")
    def validate_times(self) -> "DailyOpenComparisonParameters":
        if self.entry_time.tzinfo is not None or self.hard_close_time.tzinfo is not None:
            raise ValueError("session times must not contain timezone offsets")
        if self.entry_time >= self.hard_close_time:
            raise ValueError("decision time must be before hard-close time")
        return self


PARAMETERS: Dict[str, Type[Parameters]] = {
    "simple-moving-average": SMAParameters,
    "two-candle-limit": TwoCandleParameters,
    "one-bar-momentum": OneBarMomentumParameters,
    "consecutive-limit": ConsecutiveLimitParameters,
    "daily-open-comparison": DailyOpenComparisonParameters,
}

DETAILS = {
    "simple-moving-average": ("Simple moving average", "implemented"),
    "two-candle-limit": ("Two-candle limit", "implemented"),
    "one-bar-momentum": ("One-bar momentum", "implemented"),
    "consecutive-limit": ("Consecutive candle limit", "planned"),
    "daily-open-comparison": ("Daily open comparison", "planned"),
}

DEFAULT_SOURCES = {
    "simple-moving-average": "def on_bar(bar, state):\n    pass\n",
    "two-candle-limit": "def on_bar(bar, state):\n    pass\n",
    "one-bar-momentum": (
        "def on_bar(bar, state):\n"
        "    if state.positions:\n"
        "        closePosition(positionId=state.positions[0].id, size=state.parameters['volume'])\n"
        "    elif bar.close > bar.open:\n"
        "        createPosition(size=state.parameters['volume'], direction=LONG)\n"
    ),
    "consecutive-limit": "def on_bar(bar, state):\n    pass\n",
    "daily-open-comparison": "def on_bar(bar, state):\n    pass\n",
}


def algorithms():
    return [
        {
            "id": identifier,
            "name": DETAILS[identifier][0],
            "status": DETAILS[identifier][1],
            "executable": identifier == "one-bar-momentum",
            "parameters": parameter_model.model_json_schema(),
            "default_source": DEFAULT_SOURCES[identifier],
        }
        for identifier, parameter_model in PARAMETERS.items()
    ]
