"""Validated configuration for the local backtest workspace."""

import re
import sys
from datetime import date
from decimal import Decimal, localcontext
from itertools import product
from typing import Any, Dict, Literal, Optional
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from api.catalog import DEFAULT_SOURCES, PARAMETERS
from backtest.strategies.dsl import AlgorithmDSL

if sys.version_info < (3, 9):
    from backports.zoneinfo import ZoneInfo, ZoneInfoNotFoundError
else:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=1024)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    setup_id: UUID


class DataSource(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["url", "upload"]
    url: Optional[str] = Field(default=None, max_length=2048)
    upload_id: Optional[str] = None

    @model_validator(mode="after")
    def validate_source(self) -> "DataSource":
        if self.kind == "upload":
            if (
                self.url is not None
                or not self.upload_id
                or not re.fullmatch(r"[0-9a-f]{32}", self.upload_id)
            ):
                raise ValueError("upload source requires a valid upload ID and no URL")
            return self
        if not self.url or self.upload_id is not None:
            raise ValueError("URL source requires a URL and no upload ID")
        try:
            url = urlsplit(self.url)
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
        return self


class LinearTradingRulesDraft(BaseModel):
    """Unexecuted linear-contract rules for one broker and pair."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    broker: str = Field(min_length=1, max_length=100)
    trading_pair: str = Field(min_length=1, max_length=100)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    tick_size: Decimal = Field(gt=0, allow_inf_nan=False)
    tick_value: Decimal = Field(gt=0, allow_inf_nan=False)
    margin_per_contract: Decimal = Field(ge=0, allow_inf_nan=False)
    round_trip_fee_per_contract: Decimal = Field(ge=0, allow_inf_nan=False)
    allows_limit_orders: bool = Field(default=True, strict=True)
    daily_withholding_percent: Decimal = Field(ge=0, le=100, allow_inf_nan=False)
    monthly_tax_percent: Decimal = Field(ge=0, le=100, allow_inf_nan=False)
    carry_monthly_losses: bool = Field(strict=True)
    carry_unused_withholding: bool = Field(strict=True)
    tax_settlement: Optional[Literal["local_period_end"]] = None
    partial_month_settlement: Optional[Literal["pending"]] = None
    tax_rounding: Optional[Literal["half_up"]] = None
    currency_places: Optional[int] = Field(default=None, ge=0, le=12, strict=True)


class BacktestSetup(BaseModel):
    """A saved setup, not an executed or validated backtest."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    algorithm: str = Field(min_length=1, max_length=100)
    algorithm_source: Optional[str] = Field(default=None, max_length=32000)
    algorithm_version: int = Field(default=1, ge=1)
    working_timeframe_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    parameters: Dict[str, Any]
    broker: str = Field(min_length=1, max_length=100)
    trading_pair: str = Field(min_length=1, max_length=100)
    source: DataSource
    timestamp_column: str = Field(default="DateTime_UTC", min_length=1, max_length=100)
    bar_minutes: int = Field(default=1, ge=1, le=1440)
    start_date: date
    end_date: date
    timezone: str = Field(default="America/Sao_Paulo", min_length=1, max_length=100)
    initial_balance: Decimal = Field(default=Decimal("100000"), ge=0, allow_inf_nan=False)
    allow_negative_balance: bool = False
    position_mode: Literal["NETTING", "HEDGING"] = "NETTING"

    @model_validator(mode="after")
    def validate_setup(self) -> "BacktestSetup":
        parameter_model = PARAMETERS.get(self.algorithm)
        if parameter_model is None:
            raise ValueError("unknown or untrusted algorithm")
        self.parameters = parameter_model.model_validate(self.parameters).model_dump(mode="json")
        if self.algorithm_source is None:
            self.algorithm_source = DEFAULT_SOURCES[self.algorithm]
        program = AlgorithmDSL(self.algorithm_source)
        if (
            self.working_timeframe_minutes is not None
            and self.working_timeframe_minutes % self.bar_minutes
        ):
            raise ValueError("working timeframe must be a multiple of the market data timeframe")
        for minutes in program.timeframe_references.values():
            if minutes > 1440 or minutes % self.bar_minutes:
                raise ValueError(
                    "referenced timeframes must be no more than 1440 minutes and "
                    "multiples of the market data timeframe"
                )
        if self.start_date > self.end_date:
            raise ValueError("start date must not be after end date")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("timezone must be a valid IANA timezone") from exc
        return self


class AlgorithmSourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    source: str = Field(min_length=1, max_length=32000)


class ParameterRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: Decimal = Field(allow_inf_nan=False, max_digits=24, decimal_places=12)
    end: Decimal = Field(allow_inf_nan=False, max_digits=24, decimal_places=12)
    step: Decimal = Field(gt=0, allow_inf_nan=False, max_digits=24, decimal_places=12)

    @model_validator(mode="after")
    def validate_range(self) -> "ParameterRange":
        if self.start > self.end:
            raise ValueError("range start must not exceed its end")
        with localcontext() as context:
            context.prec = 64
            if (self.end - self.start) % self.step:
                raise ValueError("range end must be reachable by its step")
        return self


class OptimizationDraft(BaseModel):
    """A saved genetic optimization setup, not an executing job."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    setup_id: UUID
    ranges: Dict[str, ParameterRange] = Field(min_length=1, max_length=16)
    method: Literal["fast_genetic"] = "fast_genetic"
    fitness: Literal["recovery_factor", "net_profit", "sharpe_ratio"] = "recovery_factor"
    population: int = Field(ge=2, le=100000)
    generations: int = Field(ge=1, le=100000)
    seed: int = Field(ge=0, le=4294967295)
    interruption_policy: Literal["resume"] = "resume"

    def validate_for_setup(self, setup: BacktestSetup) -> None:
        parameter_model = PARAMETERS[setup.algorithm]
        for name, bounds in self.ranges.items():
            field = parameter_model.model_fields.get(name)
            if field is None or field.annotation not in (int, Decimal):
                raise ValueError("range parameter {} is not numeric".format(name))
            if field.annotation is int and any(
                value != value.to_integral_value()
                for value in (bounds.start, bounds.end, bounds.step)
            ):
                raise ValueError("range parameter {} requires whole numbers".format(name))
        names = tuple(self.ranges)
        endpoints = ((self.ranges[name].start, self.ranges[name].end) for name in names)
        for values in product(*endpoints):
            parameter_model.model_validate({**setup.parameters, **dict(zip(names, values))})
