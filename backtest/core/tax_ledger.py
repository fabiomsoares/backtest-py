"""Period-based accounting for realized trading profit and withholding."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional, Tuple, Union


@dataclass(frozen=True)
class TaxPolicy:
    timezone: tzinfo
    daily_withholding_rate: Decimal
    monthly_tax_rate: Decimal
    carry_monthly_losses: bool
    carry_unused_withholding: bool
    currency_places: int

    def __post_init__(self) -> None:
        if not isinstance(self.timezone, tzinfo):
            raise ValueError("tax policy requires an explicit timezone")
        for rate in (self.daily_withholding_rate, self.monthly_tax_rate):
            if (
                not isinstance(rate, Decimal)
                or not rate.is_finite()
                or not Decimal("0") <= rate <= Decimal("1")
            ):
                raise ValueError("tax rates must be finite and between zero and one")
        if not isinstance(self.carry_monthly_losses, bool) or not isinstance(
            self.carry_unused_withholding, bool
        ):
            raise ValueError("tax carry-forward settings must be boolean")
        if (
            not isinstance(self.currency_places, int)
            or isinstance(self.currency_places, bool)
            or not 0 <= self.currency_places <= 12
        ):
            raise ValueError("currency_places must be between zero and twelve")


@dataclass(frozen=True)
class DailyTaxSettlement:
    day: date
    timestamp: datetime
    net_profit: Decimal
    withholding: Decimal


@dataclass(frozen=True)
class MonthlyTaxSettlement:
    month: date
    timestamp: datetime
    net_profit: Decimal
    losses_applied: Decimal
    taxable_profit: Decimal
    tax: Decimal
    withholding_credit_used: Decimal
    cash_due: Decimal
    losses_carried: Decimal
    withholding_carried: Decimal


@dataclass(frozen=True)
class TaxSnapshot:
    day: Optional[date]
    month: Optional[date]
    day_net_profit: Decimal
    month_net_profit: Decimal
    losses_carried: Decimal
    withholding_credit: Decimal
    projected_monthly_tax: Decimal


TaxSettlement = Union[DailyTaxSettlement, MonthlyTaxSettlement]


class TaxLedger:
    """Aggregate net realized P&L, settling only completed local periods."""

    def __init__(self, policy: TaxPolicy) -> None:
        self.policy = policy
        self._day: Optional[date] = None
        self._month: Optional[date] = None
        self._day_profit = Decimal("0")
        self._month_profit = Decimal("0")
        self._day_has_trades = False
        self._month_has_trades = False
        self._losses = Decimal("0")
        self._credit = Decimal("0")
        self._last_time: Optional[datetime] = None
        self._quantum = Decimal("1").scaleb(-policy.currency_places)

    def _round(self, value: Decimal) -> Decimal:
        return value.quantize(self._quantum, rounding=ROUND_HALF_UP)

    def _boundary(self, day: date) -> datetime:
        local = datetime.combine(day, time.min, tzinfo=self.policy.timezone)
        return local.astimezone(timezone.utc)

    def record(self, timestamp: datetime, net_profit: Decimal) -> Tuple[TaxSettlement, ...]:
        """Record realized profit after fees, returning any earlier settlements."""
        if not isinstance(net_profit, Decimal) or not net_profit.is_finite():
            raise ValueError("realized net profit must be finite")
        settlements = self.advance(timestamp)
        if self._day is None:
            self._day = timestamp.astimezone(self.policy.timezone).date()
            self._month = self._day.replace(day=1)
        self._day_profit += net_profit
        self._month_profit += net_profit
        self._day_has_trades = True
        self._month_has_trades = True
        return settlements

    def advance(self, timestamp: datetime) -> Tuple[TaxSettlement, ...]:
        """Settle periods whose local end has been reached by ``timestamp``."""
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("tax ledger timestamps must be timezone-aware")
        now = timestamp.astimezone(timezone.utc)
        if self._last_time is not None and now < self._last_time:
            raise ValueError("tax ledger timestamps must be chronological")
        local_day = now.astimezone(self.policy.timezone).date()
        if self._day is not None and local_day < self._day:
            raise ValueError("local calendar moved backwards")
        settlements: List[TaxSettlement] = []
        if self._day is not None and local_day > self._day:
            if self._day_has_trades:
                withholding = self._round(
                    max(self._day_profit, Decimal("0")) * self.policy.daily_withholding_rate
                )
                self._credit += withholding
                settlements.append(
                    DailyTaxSettlement(
                        self._day,
                        self._boundary(self._day + timedelta(days=1)),
                        self._day_profit,
                        withholding,
                    )
                )
            next_month = local_day.replace(day=1)
            if self._month is not None and next_month > self._month:
                if self._month_has_trades:
                    settlements.append(self._settle_month(self._month))
                self._month = next_month
                self._month_profit = Decimal("0")
                self._month_has_trades = False
            self._day = local_day
            self._day_profit = Decimal("0")
            self._day_has_trades = False
        self._last_time = now
        return tuple(settlements)

    def _settle_month(self, month: date) -> MonthlyTaxSettlement:
        following_month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        taxable_profit = max(self._month_profit - self._losses, Decimal("0"))
        losses_applied = min(self._losses, max(self._month_profit, Decimal("0")))
        tax = self._round(taxable_profit * self.policy.monthly_tax_rate)
        credit_used = min(tax, self._credit)
        cash_due = tax - credit_used
        self._losses = (
            max(self._losses - self._month_profit, Decimal("0"))
            if self.policy.carry_monthly_losses
            else Decimal("0")
        )
        self._credit = (
            self._credit - credit_used if self.policy.carry_unused_withholding else Decimal("0")
        )
        return MonthlyTaxSettlement(
            month,
            self._boundary(following_month),
            self._month_profit,
            losses_applied,
            taxable_profit,
            tax,
            credit_used,
            cash_due,
            self._losses,
            self._credit,
        )

    def snapshot(self) -> TaxSnapshot:
        """Return the current, provisional tax state without settling it."""
        taxable_profit = max(self._month_profit - self._losses, Decimal("0"))
        return TaxSnapshot(
            self._day,
            self._month,
            self._day_profit,
            self._month_profit,
            self._losses,
            self._credit,
            self._round(taxable_profit * self.policy.monthly_tax_rate),
        )
