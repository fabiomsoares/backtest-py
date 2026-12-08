"""Validated configuration for the local backtest workspace."""

from datetime import date, time
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BacktestSetup(BaseModel):
    """A saved setup, not an executed or validated backtest."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    algorithm: Literal["consecutive-limit"] = "consecutive-limit"
    broker: Literal["XP"] = "XP"
    trading_pair: Literal["WIN$NBRL"] = "WIN$NBRL"
    source_url: str = Field(min_length=1, max_length=2048)
    timestamp_column: str = Field(default="DateTime_UTC", min_length=1, max_length=100)
    bar_minutes: int = Field(default=15, ge=1, le=1440)
    start_date: date
    end_date: date
    timezone: Literal["America/Sao_Paulo"] = "America/Sao_Paulo"
    opening_time: time
    closing_time: time
    hard_close_time: time
    consecutive_bars: int = Field(ge=1, le=10000)
    entry_offset: Decimal = Field(ge=0, allow_inf_nan=False)
    channel_points: Decimal = Field(gt=0, allow_inf_nan=False)
    risk_reward: Decimal = Field(gt=0, allow_inf_nan=False)
    volume: Decimal = Field(gt=0, allow_inf_nan=False)
    initial_balance: Decimal = Field(default=Decimal("100000"), gt=0, allow_inf_nan=False)
    max_positions: int = Field(ge=1)
    max_daily_losses: int = Field(ge=1)
    max_daily_wins: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_setup(self) -> "BacktestSetup":
        try:
            url = urlsplit(self.source_url)
            port = url.port
        except ValueError as exc:
            raise ValueError("source URL is invalid") from exc
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError("source URL must be HTTPS without credentials or a fragment")
        if self.start_date > self.end_date:
            raise ValueError("start date must not be after end date")
        times = (self.opening_time, self.closing_time, self.hard_close_time)
        if any(value.tzinfo is not None for value in times):
            raise ValueError("session times must not contain timezone offsets")
        if not self.opening_time < self.closing_time <= self.hard_close_time:
            raise ValueError("session times must satisfy opening < closing <= hard close")
        return self
