import json
from datetime import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def study():
    notebook_path = Path(__file__).resolve().parents[1] / "examples" / "win_channel_eod_study.ipynb"
    notebook = json.loads(notebook_path.read_text(encoding="utf-8"))
    source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == "study-functions")
    namespace = {"np": np, "pd": pd}
    exec(compile(source, str(notebook_path), "exec"), namespace)
    return namespace


@pytest.fixture
def bars():
    timestamps = pd.date_range("2026-12-18 15:45", periods=8, freq="15min", tz="America/Sao_Paulo")
    return pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": [100, 100, 120, 120, 120, 120, 120, 120],
            "high": [110, 108, 150, 125, 127, 126, 130, 999],
            "low": [90, 92, 80, 115, 116, 117, 118, 1],
            "close": [100, 100, 120, 120, 120, 120, 120, 120],
        }
    )


def test_prior_channel_and_future_exclude_signal_and_cutoff(study, bars):
    dataset = study["compile_study"](bars, [2], time(16, 30), time(16, 30), time(17, 30))
    row = dataset.iloc[0]
    assert len(dataset) == 1
    assert row["timestamp"] == bars.loc[2, "timestamp"]
    assert row["decision_time"] == bars.loc[3, "timestamp"]
    assert (row["prior_low"], row["prior_high"], row["score"]) == (90, 110, 2)
    assert (row["remaining_low"], row["remaining_high"]) == (115, 130)
    assert (row["low_change"], row["high_change"]) == (-5, 10)


def test_missing_future_bar_is_excluded_but_lookback_uses_available_bars(study, bars):
    incomplete = bars.drop(index=5)
    dataset = study["compile_study"](incomplete, [2], time(16, 30), time(17, 0), time(17, 30))
    assert dataset.empty


def test_lookback_crosses_sessions_and_includes_after_close_bars(study, bars):
    next_day = pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2026-12-21 09:00", "2026-12-21 17:15", freq="15min", tz="America/Sao_Paulo"
            ),
            "open": 100,
            "high": 110,
            "low": 90,
            "close": 100,
        }
    )
    dataset = study["compile_study"](
        pd.concat([bars, next_day], ignore_index=True), [1], time(9, 15), time(9, 15), time(17, 30)
    )
    row = dataset.iloc[0]
    assert (row["prior_low"], row["prior_high"]) == (1, 999)
    assert row["score"] == pytest.approx(2 * (100 - 1) / (999 - 1) - 1)


def test_zero_width_lookback_is_excluded(study, bars):
    bars.loc[1, ["open", "high", "low", "close"]] = 100
    dataset = study["compile_study"](bars, [1], time(16, 30), time(16, 30), time(17, 30))
    assert dataset.empty


def test_query_filters_time_score_and_date(study, bars):
    dataset = study["compile_study"](bars, [1, 2], time(16, 30), time(17, 0), time(17, 30))
    selected = study["select_observations"](dataset, 2, 1.95, 0.05, time(16, 30))
    assert len(selected) == 1
    assert study["select_observations"](
        dataset, 2, 2, 0, time(16, 30), end_date="2026-12-17"
    ).empty
    with pytest.raises(ValueError, match="Lookback not present"):
        study["select_observations"](dataset, 999, 0, 0.1, time(16, 30))
