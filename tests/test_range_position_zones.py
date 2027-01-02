import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from api.models.schemas import ZoneInfo
from backtest.strategies.range_position import RangePositionSettings

NOTEBOOK = Path(__file__).parents[1] / "examples" / "win_range_position_zones.ipynb"


@pytest.fixture(scope="module")
def zones():
    namespace = {}
    for cell in json.loads(NOTEBOOK.read_text())["cells"]:
        source = "".join(cell["source"])
        if source.startswith("from collections import Counter"):
            exec(source, namespace)
        for name in ("def prepare_signals", "class FilteredRangePosition"):
            if name in source:
                # Keep the definitions, not the full-history runs that follow them.
                marker = "\nsignals = " if name == "def prepare_signals" else "\nassert_same_trades("
                exec(source[: source.index(marker)], namespace)
    return namespace


def random_bars(seed):
    rng = np.random.default_rng(seed)
    stamps = []
    for number, day in enumerate(pd.bdate_range("2026-03-02", periods=60)):
        # Every seventh session stops early, so a position can be carried overnight.
        last = "12:00" if number % 7 == 3 else "18:00"
        stamps += list(pd.date_range(f"{day.date()} 09:00", f"{day.date()} {last}", freq="15min"))
    index = pd.DatetimeIndex(stamps).tz_localize("America/Sao_Paulo").tz_convert("UTC")
    close = 100000 + np.cumsum(rng.integers(-40, 41, len(index))) * 5
    open_ = np.r_[close[0], close[:-1]] + rng.integers(-20, 21, len(index)) * 5
    wick = rng.integers(0, 30, (2, len(index))) * 5
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + wick[0],
            "low": np.minimum(open_, close) - wick[1],
            "close": close,
            "volume": 1,
        },
        index=index,
    ).astype(float)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"time_from": 630, "time_to": 900, "body_min": -100, "body_max": 200, "width_max": 1500},
    ],
)
def test_simulator_matches_engine_trade_by_trade(zones, changes):
    timezone = ZoneInfo("America/Sao_Paulo")
    settings = RangePositionSettings(lookback=8)
    bars = random_bars(seed=3)
    filters = {**zones["NO_FILTER"], **changes}
    signals = zones["prepare_signals"](bars, settings, timezone)
    simulated = zones["simulate"](signals, settings, filters)
    assert {"stop_loss", "take_profit"} <= set(simulated.reason)
    zones["assert_same_trades"](
        zones["run_engine"](bars, settings, filters, timezone), simulated
    )
