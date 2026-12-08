"""Tests for daily withholding and monthly tax settlements."""

import sys
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from backtest.core.tax_ledger import DailyTaxSettlement, MonthlyTaxSettlement, TaxLedger, TaxPolicy

if sys.version_info < (3, 9):
    from backports.zoneinfo import ZoneInfo
else:
    from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")


def ledger():
    return TaxLedger(TaxPolicy(TZ, Decimal("0.01"), Decimal("0.20"), True, True, 2))


def at(year, month, day, hour=12, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=TZ)


def test_daily_net_profit_is_withheld_and_credited_against_monthly_tax():
    taxes = ledger()
    taxes.record(at(2025, 1, 2), Decimal("120"))
    taxes.record(at(2025, 1, 2, 13), Decimal("-20"))
    events = taxes.record(at(2025, 1, 3), Decimal("-40"))
    assert len(events) == 1 and isinstance(events[0], DailyTaxSettlement)
    assert events[0].net_profit == Decimal("100")
    assert events[0].withholding == Decimal("1.00")
    events = taxes.advance(at(2025, 2, 1, 0))
    assert len(events) == 2
    day, month = events
    assert isinstance(day, DailyTaxSettlement) and day.withholding == Decimal("0")
    assert isinstance(month, MonthlyTaxSettlement)
    assert month.net_profit == Decimal("60")
    assert month.taxable_profit == Decimal("60")
    assert month.tax == Decimal("12.00")
    assert month.withholding_credit_used == Decimal("1.00")
    assert month.cash_due == Decimal("11.00")
    assert month.timestamp == datetime(2025, 2, 1, 3, tzinfo=timezone.utc)


def test_partial_periods_remain_pending_and_end_at_local_midnight():
    taxes = ledger()
    taxes.record(at(2025, 1, 15), Decimal("100"))
    assert taxes.advance(at(2025, 1, 15, 23, 59)) == ()
    state = taxes.snapshot()
    assert state.day_net_profit == state.month_net_profit == Decimal("100")
    assert state.withholding_credit == Decimal("0")
    assert state.projected_monthly_tax == Decimal("20.00")
    daily = taxes.advance(datetime(2025, 1, 16, 3, tzinfo=timezone.utc))
    assert len(daily) == 1 and daily[0].withholding == Decimal("1.00")
    assert taxes.advance(at(2025, 1, 31, 23, 59)) == ()
    monthly = taxes.advance(at(2025, 2, 1, 0))
    assert len(monthly) == 1 and monthly[0].cash_due == Decimal("19.00")


def test_losses_and_unused_withholding_carry_forward():
    taxes = ledger()
    taxes.record(at(2025, 1, 2), Decimal("100"))
    taxes.record(at(2025, 1, 3), Decimal("-99"))
    january = taxes.advance(at(2025, 2, 1, 0))[-1]
    assert isinstance(january, MonthlyTaxSettlement)
    assert january.tax == Decimal("0.20")
    assert january.cash_due == Decimal("0")
    assert january.withholding_carried == Decimal("0.80")
    taxes.record(at(2025, 2, 3), Decimal("-20"))
    february = taxes.advance(at(2025, 3, 1, 0))[-1]
    assert isinstance(february, MonthlyTaxSettlement)
    assert february.losses_carried == Decimal("20")
    assert february.withholding_carried == Decimal("0.80")
    taxes.record(at(2025, 3, 3), Decimal("100"))
    march = taxes.advance(at(2025, 4, 1, 0))[-1]
    assert isinstance(march, MonthlyTaxSettlement)
    assert march.losses_applied == Decimal("20")
    assert march.taxable_profit == Decimal("80")
    assert march.tax == Decimal("16.00")
    assert march.withholding_credit_used == Decimal("1.80")
    assert march.cash_due == Decimal("14.20")
    assert march.losses_carried == march.withholding_carried == Decimal("0")


def test_half_cent_taxes_are_rounded_half_up():
    taxes = ledger()
    taxes.record(at(2025, 1, 2), Decimal("0.50"))
    daily = taxes.advance(at(2025, 1, 3, 0))[0]
    assert isinstance(daily, DailyTaxSettlement)
    assert daily.withholding == Decimal("0.01")
    other = ledger()
    other.record(at(2025, 1, 2), Decimal("0.025"))
    monthly = other.advance(at(2025, 2, 1, 0))[-1]
    assert isinstance(monthly, MonthlyTaxSettlement)
    assert monthly.tax == Decimal("0.01")


def test_disabled_carry_forward_discards_unused_credit_and_loss():
    taxes = TaxLedger(TaxPolicy(TZ, Decimal("0.01"), Decimal("0.20"), False, False, 2))
    taxes.record(at(2025, 1, 2), Decimal("100"))
    taxes.record(at(2025, 1, 3), Decimal("-120"))
    monthly = taxes.advance(at(2025, 2, 1, 0))[-1]
    assert isinstance(monthly, MonthlyTaxSettlement)
    assert monthly.net_profit == Decimal("-20")
    assert monthly.losses_carried == monthly.withholding_carried == Decimal("0")
    assert taxes.snapshot().withholding_credit == Decimal("0")


def test_day_settlement_handles_missing_local_midnight():
    taxes = ledger()
    taxes.record(at(2018, 11, 3), Decimal("100"))
    assert taxes.advance(datetime(2018, 11, 4, 2, 59, tzinfo=timezone.utc)) == ()
    settlement = taxes.advance(datetime(2018, 11, 4, 3, 0, tzinfo=timezone.utc))
    assert len(settlement) == 1
    assert settlement[0].timestamp == datetime(2018, 11, 4, 3, 0, tzinfo=timezone.utc)
    assert taxes.advance(datetime(2018, 11, 4, 3, 0, tzinfo=timezone.utc)) == ()


def test_invalid_or_nonchronological_data_is_rejected():
    taxes = ledger()
    with pytest.raises(ValueError, match="timezone-aware"):
        taxes.record(datetime(2025, 1, 1), Decimal("1"))
    with pytest.raises(ValueError, match="finite"):
        taxes.record(at(2025, 1, 2), Decimal("NaN"))
    taxes.record(at(2025, 1, 2), Decimal("1"))
    with pytest.raises(ValueError, match="chronological"):
        taxes.advance(at(2025, 1, 1))
    with pytest.raises(ValueError, match="tax rates"):
        TaxPolicy(TZ, Decimal("1.01"), Decimal("0.2"), True, True, 2)
    with pytest.raises(ValueError, match="carry-forward"):
        TaxPolicy(TZ, Decimal("0.01"), Decimal("0.2"), "false", True, 2)
