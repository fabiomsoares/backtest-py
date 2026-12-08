"""Memory-bounded parquet input for small simulation samples."""

from decimal import Decimal
from typing import List, Optional

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backtest.models.market_data import BarData, TimeFrame, TimeUnit


def load_parquet_bars(
    path: str,
    symbol: str,
    max_bars: Optional[int] = None,
    *,
    timeframe: Optional[TimeFrame] = None,
    timestamp_column: Optional[str] = None,
) -> List[BarData]:
    """Read the first physical rows, stopping before materializing the full file.

    Input must be chronological. ``None`` explicitly reads the entire file;
    a positive limit bounds decoded batches and constructed bars. An explicit
    timestamp column takes precedence over a datetime index.
    """
    if max_bars is not None and max_bars <= 0:
        raise ValueError("max_bars must be positive or None")
    batch_size = min(max_bars, 4096) if max_bars is not None else 4096
    bars: List[BarData] = []
    if timeframe is None:
        timeframe = TimeFrame(unit=TimeUnit.MINUTE, multiplier=1)
    with pq.ParquetFile(path) as parquet:
        columns = None
        if timestamp_column is not None:
            names = parquet.schema_arrow.names
            lowered = [name.lower() for name in names]
            if len(set(lowered)) != len(lowered):
                raise ValueError("parquet column names must be unique ignoring case")
            wanted = {timestamp_column.lower(), "open", "high", "low", "close", "volume"}
            columns = [name for name in names if name.lower() in wanted]
        for batch in parquet.iter_batches(
            batch_size=batch_size, use_threads=False, columns=columns
        ):
            if max_bars is not None:
                batch = batch.slice(0, max_bars - len(bars))
            frame = pa.Table.from_batches([batch]).to_pandas()
            frame.columns = [str(column).lower() for column in frame.columns]
            if timestamp_column is not None:
                time_column = timestamp_column.lower()
                if time_column not in frame.columns:
                    raise ValueError(
                        "parquet missing timestamp column: {}".format(timestamp_column)
                    )
                frame = frame.set_index(time_column)
            elif not isinstance(frame.index, pd.DatetimeIndex):
                time_column = next(
                    (
                        column
                        for column in ("datetime", "timestamp", "date", "time")
                        if column in frame.columns
                    ),
                    None,
                )
                if time_column is None:
                    raise ValueError("parquet needs a datetime index or datetime column")
                frame = frame.set_index(time_column)
            frame.index = pd.to_datetime(frame.index)
            missing = {"open", "high", "low", "close"}.difference(frame.columns)
            if missing:
                raise ValueError("parquet missing columns: {}".format(sorted(missing)))
            for timestamp, row in frame.iterrows():
                if pd.isna(timestamp):
                    raise ValueError("parquet timestamps cannot be missing")
                if bars and timestamp <= bars[-1].timestamp:
                    raise ValueError("parquet timestamps must be strictly increasing")
                prices = {
                    name: Decimal(str(row[name])) for name in ("open", "high", "low", "close")
                }
                volume = Decimal(str(row.get("volume", 0)))
                if any(not price.is_finite() or price <= 0 for price in prices.values()):
                    raise ValueError("parquet prices must be finite and positive")
                if not volume.is_finite():
                    raise ValueError("parquet volume must be finite")
                bars.append(
                    BarData(
                        symbol=symbol,
                        timeframe=timeframe,
                        timestamp=timestamp.to_pydatetime(),
                        volume=volume,
                        **prices,
                    )
                )
            if max_bars is not None and len(bars) >= max_bars:
                break
    if not bars:
        raise ValueError("parquet contains no bars")
    return bars
