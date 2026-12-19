import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from backtest.validation.mt5 import compare_mt5
from tests.test_core.test_causal_momentum import bar


def write_rows(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def reference_data(tmp_path):
    time = datetime(2025, 1, 2, 12, 0, tzinfo=timezone.utc)
    bars = [bar(time, "100", "110"), bar(time + timedelta(minutes=1), "120", "130")]
    results = {
        "order_history": [
            {
                "action": "OPEN",
                "status": "filled",
                "filled_at": "2025-01-02T12:01:00+00:00",
                "size": "1",
                "price": "120",
            },
            {
                "action": "CLOSE",
                "status": "filled",
                "filled_at": "2025-01-02T12:02:00+00:00",
                "size": "1",
                "price": "130",
            },
        ],
        "trades": [{"gross_pnl": "2"}],
    }
    bars_file, deals_file = tmp_path / "bars.csv", tmp_path / "deals.csv"
    bar_fields = ("time", "open", "high", "low", "close")
    bar_rows = [
        {"time": "2025.01.02 09:00:00", "open": "100", "high": "110", "low": "100", "close": "110"},
        {"time": "2025.01.02 09:01:00", "open": "120", "high": "130", "low": "120", "close": "130"},
    ]
    deal_fields = ("time", "entry", "side", "volume", "price", "profit", "commission", "swap")
    deal_rows = [
        {
            "time": "2025.01.02 09:01:00",
            "entry": "IN",
            "side": "BUY",
            "volume": "1",
            "price": "120",
            "profit": "0",
            "commission": "-0.2",
            "swap": "0",
        },
        {
            "time": "2025.01.02 09:02:00",
            "entry": "OUT",
            "side": "SELL",
            "volume": "1",
            "price": "130",
            "profit": "2",
            "commission": "-0.3",
            "swap": "0",
        },
    ]
    write_rows(bars_file, bar_fields, bar_rows)
    write_rows(deals_file, deal_fields, deal_rows)
    return bars, results, bars_file, deals_file, bar_fields, bar_rows, deal_fields, deal_rows


def test_comparison_checks_bars_deals_and_reports_broker_costs(tmp_path):
    bars, result, bars_file, deals_file, *_ = reference_data(tmp_path)
    comparison = compare_mt5(bars, result, bars_file, deals_file, -180)
    assert comparison["matched"]
    assert comparison["python_gross_pnl"] == Decimal("2")
    assert comparison["mt5_commission"] == Decimal("-0.5")


def test_comparison_fails_on_bar_deal_and_profit_mismatches(tmp_path):
    bars, result, bars_file, deals_file, bar_fields, bar_rows, deal_fields, deal_rows = (
        reference_data(tmp_path)
    )
    bar_rows[0]["high"] = "111"
    deal_rows[1]["price"] = "129"
    deal_rows[1]["profit"] = "1.8"
    write_rows(bars_file, bar_fields, bar_rows)
    write_rows(deals_file, deal_fields, deal_rows)
    comparison = compare_mt5(bars, result, bars_file, deals_file, -180)
    assert not comparison["matched"]
    assert comparison["errors"] == [
        "bar 0 high differs",
        "fill 1 price differs",
        "closed trade 0 gross P&L differs",
    ]


def test_missing_mt5_deals_is_not_a_success(tmp_path):
    bars, result, bars_file, deals_file, _, _, deal_fields, _ = reference_data(tmp_path)
    result["order_history"] = []
    result["trades"] = []
    write_rows(deals_file, deal_fields, [])
    comparison = compare_mt5(bars, result, bars_file, deals_file, -180)
    assert not comparison["matched"]
    assert "no deals" in comparison["errors"][0]
