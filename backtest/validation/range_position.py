"""Read MT5 evidence and compare RangePosition runs without hiding mismatches."""

from dataclasses import fields
from datetime import time, timezone
from decimal import Decimal
from pathlib import Path
import re
from typing import Any, Dict, Mapping

import pandas as pd
import pyarrow.parquet as pq

from backtest.strategies.range_position import RangePositionSettings


def read_mt5_text(path: Path) -> str:
    raw = path.read_bytes()
    return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")


def read_inputs(text: str) -> Dict[str, str]:
    return dict(re.findall(r"\b(Inp\w+)=([^\r\n]+)", text))


def settings_from_inputs(inputs: Mapping[str, str]) -> RangePositionSettings:
    names = {
        "lookback": "InpLookback",
        "threshold": "InpThreshold",
        "cross_only": "InpThresholdCrossOnly",
        "countertrend": "InpRegime",
        "max_positions": "InpMaxOpenPositions",
        "max_volume": "InpMaxOpenVolume",
        "max_entries": "InpMaxPositionsPerDay",
        "max_losses": "InpMaxLossesPerDay",
        "max_wins": "InpMaxWinsPerDay",
        "volume": "InpVolume",
        "stop_points": "InpStopLossPoints",
        "take_points": "InpTakeProfitPoints",
        "correct_stops": "InpCorrectStopsAfterFill",
    }
    values: Dict[str, Any] = {}
    defaults = RangePositionSettings()
    for field in fields(defaults):
        if field.name not in names:
            continue
        key = names[field.name]
        if key not in inputs:
            raise ValueError("missing MT5 input: {}".format(key))
        raw = inputs[key].strip()
        default = getattr(defaults, field.name)
        if field.name == "countertrend":
            if raw not in ("0", "1"):
                raise ValueError("InpRegime must be 0 or 1")
            values[field.name] = raw == "1"
        elif isinstance(default, bool):
            if raw not in ("true", "false"):
                raise ValueError("{} must be true or false".format(key))
            values[field.name] = raw == "true"
        elif isinstance(default, Decimal):
            values[field.name] = Decimal(raw)
        else:
            values[field.name] = int(raw)
    for name, prefix in (("start", "Start"), ("end", "End"), ("hard_close", "HardClose")):
        key = "Inp{}Time".format(prefix)
        if key in inputs:
            values[name] = time.fromisoformat(inputs[key].strip())
        else:
            minute = int(inputs["Inp{}Minute".format(prefix)])
            values[name] = time(minute // 60, minute % 60)
    # The minute-based preset belongs to a different EA revision. Only its
    # unshifted, server-time, index-point configuration has equivalent semantics.
    if "InpUseServerTime" in inputs and inputs["InpUseServerTime"].strip() != "true":
        raise ValueError("non-server-time presets are not supported by this EA analogue")
    if int(inputs.get("InpScheduleOffsetMinutes", "0")) != 0:
        raise ValueError("shifted preset schedules are not supported")
    if int(inputs.get("InpStopDistanceUnit", "0")) != 0:
        raise ValueError("preset stop units must be index points")
    return RangePositionSettings(**values)


FILL = re.compile(
    r"(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}:\d{2})\s+FILL \| "
    r"(BUY|SELL) ([\d.]+) (\S+) @ ([\d.]+) \| SL @ ([\d.]+) & TP @ ([\d.]+)"
    r" \| (DEAL_ENTRY_\w+) \| Reason=(DEAL_REASON_\w+) \| Deal=(\d+)"
)


def parse_mt5_log(path: Path, tz: Any) -> Dict[str, Any]:
    text = read_mt5_text(path)
    inputs = read_inputs(text)
    trades = []
    opened = None
    seen = set()
    for match in FILL.finditer(text):
        stamp, direction, volume, symbol, price, stop, take, entry, reason, deal = match.groups()
        if deal in seen:
            raise ValueError("duplicate MT5 deal: {}".format(deal))
        seen.add(deal)
        timestamp = pd.Timestamp(stamp.replace(".", "-")).tz_localize(tz).tz_convert("UTC")
        row = {
            "timestamp": timestamp,
            "side": 1 if direction == "BUY" else -1,
            "volume": Decimal(volume),
            "symbol": symbol,
            "price": Decimal(price),
            "stop_loss": Decimal(stop),
            "take_profit": Decimal(take),
            "deal": deal,
        }
        if entry == "DEAL_ENTRY_IN":
            if opened is not None:
                raise ValueError("log parser supports one unscaled position at a time")
            opened = row
        elif entry == "DEAL_ENTRY_OUT":
            if opened is None or row["volume"] != opened["volume"] or row["side"] == opened["side"]:
                raise ValueError("unmatched or partial MT5 exit: {}".format(deal))
            if symbol != opened["symbol"]:
                raise ValueError("MT5 exit symbol differs from its entry")
            trades.append(
                {
                    "opened_at": opened["timestamp"],
                    "timestamp": timestamp,
                    "side": opened["side"],
                    "volume": opened["volume"],
                    "entry_price": opened["price"],
                    "exit_price": row["price"],
                    "stop_loss": opened["stop_loss"],
                    "take_profit": opened["take_profit"],
                    "reason": {
                        "DEAL_REASON_SL": "stop_loss",
                        "DEAL_REASON_TP": "take_profit",
                        "DEAL_REASON_EXPERT": "hard_close",
                    }.get(reason, reason),
                    "entry_deal": opened["deal"],
                    "exit_deal": deal,
                    "points": (row["price"] - opened["price"]) * opened["side"],
                }
            )
            opened = None
        else:
            raise ValueError("unsupported MT5 entry type: {}".format(entry))
    if not trades or opened is not None:
        raise ValueError("log must contain completed, paired trades")
    bounds = re.search(
        r"from (\d{4}\.\d{2}\.\d{2}) 00:00 to (\d{4}\.\d{2}\.\d{2}) 00:00 started", text
    )
    if bounds is None:
        raise ValueError("missing tester date boundaries")
    final_balance = re.search(r"final balance ([\d.]+) BRL", text)
    if final_balance is None:
        raise ValueError("missing tester final BRL balance")
    return {
        "inputs": inputs,
        "settings": settings_from_inputs(inputs),
        "trades": pd.DataFrame(trades),
        "start": pd.Timestamp(bounds[1].replace(".", "-")).tz_localize(tz),
        "end": pd.Timestamp(bounds[2].replace(".", "-")).tz_localize(tz),
        "final_balance": Decimal(final_balance[1]),
    }


def read_prices(path: Path, start=None, end=None, timestamps_only=False) -> pd.DataFrame:
    names = {name.lower(): name for name in pq.read_schema(path).names}
    wanted = (
        ["datetime_utc"]
        if timestamps_only
        else ["datetime_utc", "open", "high", "low", "close", "volume"]
    )
    filters = []
    if start is not None:
        filters.append((names["datetime_utc"], ">=", start.astimezone(timezone.utc)))
    if end is not None:
        filters.append((names["datetime_utc"], "<", end.astimezone(timezone.utc)))
    frame = pq.read_table(
        path,
        columns=[names[name] for name in wanted],
        filters=filters or None,
    ).to_pandas()
    frame.columns = wanted
    frame = frame.set_index("datetime_utc").sort_index()
    if frame.index.tz is None or frame.index.has_duplicates:
        raise ValueError("market data requires unique timezone-aware timestamps")
    return frame


def coverage_days(
    m1: pd.DatetimeIndex,
    m15: pd.DatetimeIndex,
    start,
    end,
    tz: Any,
    *,
    execution_start: time = time(9),
) -> pd.DataFrame:
    """Require M1 coverage from execution start to 17:30 and M15 from 09:00.

    Missing rows are not interpolated. Overnight/weekend closures are not gaps.
    Independent M15 data supplies signals before the first permitted M1 entry.
    The warmup range is checked separately by the notebook.
    """
    if (
        not isinstance(execution_start, time)
        or execution_start.tzinfo is not None
        or execution_start.second
        or execution_start.microsecond
        or not time(9) <= execution_start <= time(17, 30)
    ):
        raise ValueError("execution_start must be a minute-resolution time between 09:00 and 17:30")
    m1 = m1.tz_convert(tz)
    m15 = m15.tz_convert(tz)
    rows = []
    for day in sorted(set(m15.date)):
        midnight = pd.Timestamp(day).tz_localize(tz)
        if not start <= midnight < end:
            continue
        minutes = pd.date_range(
            midnight + pd.Timedelta(hours=9),
            midnight + pd.Timedelta(hours=17, minutes=30),
            freq="min",
        )
        signals = minutes[::15]
        execution_minutes = minutes[
            minutes
            >= midnight + pd.Timedelta(hours=execution_start.hour, minutes=execution_start.minute)
        ]
        missing_m1 = len(execution_minutes.difference(m1))
        missing_m15 = len(signals.difference(m15))
        rows.append(
            {
                "day": day,
                "missing_m1": missing_m1,
                "missing_m15": missing_m15,
                "eligible": not (missing_m1 or missing_m15),
            }
        )
    return pd.DataFrame(rows)


def compare_trades(reference: pd.DataFrame, trades) -> pd.DataFrame:
    """Outer join by entry instant; never shift trades to manufacture a match."""
    actual = pd.DataFrame(trades)
    columns = ["opened_at", "timestamp", "side", "volume", "entry_price", "exit_price", "reason"]
    if actual.empty:
        actual = pd.DataFrame(columns=columns)
    for frame in (reference, actual):
        for name in ("opened_at", "timestamp"):
            frame[name] = pd.to_datetime(frame[name], utc=True)
        for name in ("volume", "entry_price", "exit_price"):
            frame[name] = frame[name].map(lambda value: Decimal(str(value)))
    if reference.opened_at.duplicated().any() or actual.opened_at.duplicated().any():
        raise ValueError("comparison requires at most one entry per instant")
    result = (
        reference[columns]
        .merge(
            actual[columns],
            on="opened_at",
            how="outer",
            suffixes=("_mt5", "_engine"),
            indicator=True,
        )
        .sort_values("opened_at")
    )
    matched = result["_merge"] == "both"
    result["entry_match"] = (
        matched
        & (result.side_mt5 == result.side_engine)
        & (result.volume_mt5 == result.volume_engine)
        & (result.entry_price_mt5 == result.entry_price_engine)
    )
    result["outcome_match"] = (
        result.entry_match
        & (result.exit_price_mt5 == result.exit_price_engine)
        & (result.reason_mt5 == result.reason_engine)
    )
    result["exit_minute_match"] = matched & (
        result.timestamp_mt5.dt.floor("min")
        == (result.timestamp_engine - pd.Timedelta(nanoseconds=1)).dt.floor("min")
    )
    result["exact_match"] = result.outcome_match & (result.timestamp_mt5 == result.timestamp_engine)
    return result
