"""Validated configuration for the local backtest workspace."""

import re
import sys
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from api.catalog import PARAMETERS

if sys.version_info < (3, 9):
    from backports.zoneinfo import ZoneInfo, ZoneInfoNotFoundError
else:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=1024)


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
    daily_withholding_percent: Decimal = Field(ge=0, le=100, allow_inf_nan=False)
    monthly_tax_percent: Decimal = Field(ge=0, le=100, allow_inf_nan=False)
    carry_monthly_losses: bool = Field(strict=True)
    carry_unused_withholding: bool = Field(strict=True)


class BacktestSetup(BaseModel):
    """A saved setup, not an executed or validated backtest."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    algorithm: str = Field(min_length=1, max_length=100)
    parameters: Dict[str, Any]
    broker: str = Field(min_length=1, max_length=100)
    trading_pair: str = Field(min_length=1, max_length=100)
    source: DataSource
    timestamp_column: str = Field(default="DateTime_UTC", min_length=1, max_length=100)
    bar_minutes: int = Field(default=15, ge=1, le=1440)
    start_date: date
    end_date: date
    timezone: str = Field(default="America/Sao_Paulo", min_length=1, max_length=100)
    initial_balance: Decimal = Field(default=Decimal("100000"), ge=0, allow_inf_nan=False)
    allow_negative_balance: bool = False

    @model_validator(mode="after")
    def validate_setup(self) -> "BacktestSetup":
        parameter_model = PARAMETERS.get(self.algorithm)
        if parameter_model is None:
            raise ValueError("unknown or untrusted algorithm")
        self.parameters = parameter_model.model_validate(self.parameters).model_dump(mode="json")
        if self.start_date > self.end_date:
            raise ValueError("start date must not be after end date")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("timezone must be a valid IANA timezone") from exc
        return self
