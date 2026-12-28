import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


NOTEBOOK = Path(__file__).resolve().parents[1] / "examples/analysis/distribution_forecast.ipynb"


@pytest.fixture
def methods():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == "forecast-functions")
    namespace = {"np": np, "pd": pd}
    exec(compile("".join(source), str(NOTEBOOK), "exec"), namespace)
    return namespace


@pytest.fixture
def minute_bars():
    timestamp = pd.date_range("2026-01-01", periods=36, freq="min", tz="UTC")
    close = np.arange(100, 136, dtype=float)
    return pd.DataFrame(
        {
            "DateTime_UTC": timestamp,
            "open": close,
            "high": close + 2,
            "low": close - 2,
            "close": close,
        }
    )


def test_partial_path_and_nth_close_exclude_elapsed_minutes(methods, minute_bars):
    minute_bars.loc[6, "high"] = 1000  # Before the historical partial decision.
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    reference, sample = methods["forecast"](
        minutes, working, "2026-01-01 00:19:00+00:00", 3, 6, 2
    )
    assert reference == 117
    first = sample.iloc[1]
    assert first["decision"] == pd.Timestamp("2026-01-01 00:07:00+00:00")
    assert first["end"] == pd.Timestamp("2026-01-01 00:12:00+00:00")
    assert first["high"] == pytest.approx(113 / 105 - 1)
    assert first["low"] == pytest.approx(105 / 105 - 1)
    assert first["close"] == pytest.approx(111 / 105 - 1)
    assert (sample["end"] <= pd.Timestamp("2026-01-01 00:18:00+00:00")).all()
    assert len(sample) == 4


def test_forecast_does_not_read_current_or_future_bars(methods, minute_bars):
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    decision = pd.Timestamp("2026-01-01 00:19:00+00:00")
    first = methods["forecast"](minutes, working, decision, 3, 6, 2)
    minute_bars.loc[
        minute_bars["DateTime_UTC"] >= pd.Timestamp("2026-01-01 00:18:00+00:00"),
        ["open", "high", "low", "close"],
    ] = 5000
    changed_minutes, changed_working = methods["prepare_minutes"](minute_bars, 3)
    second = methods["forecast"](changed_minutes, changed_working, decision, 3, 6, 2)
    assert first[0] == second[0]
    pd.testing.assert_frame_equal(first[1], second[1])


def test_missing_minute_excludes_incomplete_windows_and_realization(methods, minute_bars):
    minute_bars = minute_bars.drop(index=10)
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    _, sample = methods["forecast"](
        minutes, working, "2026-01-01 00:25:00+00:00", 3, 7, 2
    )
    assert all(not (start <= pd.Timestamp("2026-01-01 00:10:00+00:00") < end)
               for start, end in zip(sample["decision"], sample["end"]))
    assert methods["realized"](
        minutes, "2026-01-01 00:07:00+00:00", 3, 2, 105
    ) is None
    with pytest.raises(ValueError, match="immediately preceding"):
        methods["forecast"](minutes, working, "2026-01-01 00:13:00+00:00", 3, 3, 1)


def test_walk_forward_uses_completed_historical_windows(methods, minute_bars):
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    result = methods["walk_forward"](minutes, working, 3, 6, 2, 1, 3)
    assert len(result) == 3
    for row in result.itertuples():
        reference, sample = methods["forecast"](minutes, working, row.decision, 3, 6, 2)
        actual = methods["realized"](minutes, row.decision, 3, 2, reference)
        assert row.high_mean == pytest.approx(sample["high"].mean())
        assert row.high_actual == pytest.approx(actual["high"])
        assert row.close_actual == pytest.approx(actual["close"])
        assert (sample["end"] <= row.decision).all()


def test_validation_rejects_bad_data_and_configuration(methods, minute_bars):
    duplicate = pd.concat([minute_bars, minute_bars.iloc[[-1]]], ignore_index=True)
    with pytest.raises(ValueError, match="unique"):
        methods["prepare_minutes"](duplicate, 3)
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    with pytest.raises(ValueError, match="history must exceed"):
        methods["forecast"](minutes, working, "2026-01-01 00:19+00:00", 3, 2, 2)
    with pytest.raises(ValueError, match="timezone-aware"):
        methods["forecast"](minutes, working, "2026-01-01 00:19", 3, 6, 2)
    with pytest.raises(ValueError, match="offset"):
        methods["walk_forward"](minutes, working, 3, 6, 2, 3, 1)


def test_one_candle_horizon_does_not_force_extremes_to_include_reference(methods, minute_bars):
    minute_bars.loc[4:5, ["open", "high", "low", "close"]] = [80, 81, 79, 80]
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    _, sample = methods["forecast"](
        minutes, working, "2026-01-01 00:19:00+00:00", 3, 6, 1
    )
    first = sample.iloc[0]
    assert first["high"] == pytest.approx(81 / 102 - 1)
    assert first["low"] == pytest.approx(79 / 102 - 1)
    assert first["close"] == pytest.approx(80 / 102 - 1)


def test_all_notebook_cells_execute_with_m1_data(monkeypatch, minute_bars):
    import matplotlib
    import urllib.request

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    downloads = []

    def download(url, path):
        downloads.append((url, path))
        minute_bars.to_parquet(path)

    monkeypatch.setattr(urllib.request, "urlretrieve", download)
    monkeypatch.setattr(plt, "show", lambda: None)
    namespace = {}
    try:
        for cell in notebook["cells"]:
            if cell["cell_type"] != "code":
                continue
            exec(compile("".join(cell["source"]), str(NOTEBOOK), "exec"), namespace)
            if cell["id"] == "config":
                namespace.update(
                    TIMEFRAME_MINUTES=3, HISTORY_CANDLES=6, HORIZON_CANDLES=2,
                    OFFSET_MINUTES=1, BACKTEST_DECISIONS=3, display=lambda value: None,
                )
        assert len(namespace["evaluation"]) == 3
        assert len(namespace["fig"].axes) == 3
        assert downloads == [(namespace["DATA_URL"], namespace["data_path"])]
        assert not namespace["data_path"].exists()
        for ax in namespace["fig"].axes:
            assert sum(patch.get_height() for patch in ax.patches) == pytest.approx(1)
    finally:
        plt.close("all")
