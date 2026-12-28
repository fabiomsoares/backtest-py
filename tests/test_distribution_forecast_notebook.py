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
            "volume": np.arange(1, 37),
        }
    )


def test_distribution_is_frozen_and_rebased_within_working_candle(methods, minute_bars):
    minute_bars.loc[6, "high"] = 1000
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    reference, sample = methods["forecast"](
        minutes, working, "2026-01-01 00:19:00+00:00", 3, 6, 2
    )
    boundary_reference, boundary_sample = methods["forecast"](
        minutes, working, "2026-01-01 00:18:00+00:00", 3, 6, 2
    )
    assert reference == 118
    assert boundary_reference == 117
    pd.testing.assert_frame_equal(sample, boundary_sample)
    first = sample.iloc[1]
    assert first["decision"] == pd.Timestamp("2026-01-01 00:06:00+00:00")
    assert first["end"] == pd.Timestamp("2026-01-01 00:12:00+00:00")
    assert first["high"] == pytest.approx(1000 / 105 - 1)
    assert first["low"] == pytest.approx(104 / 105 - 1)
    assert first["close"] == pytest.approx(111 / 105 - 1)
    assert (sample["end"] <= pd.Timestamp("2026-01-01 00:18:00+00:00")).all()
    assert len(sample) == 4


def test_forecast_does_not_read_current_or_future_bars(methods, minute_bars):
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    decision = pd.Timestamp("2026-01-01 00:19:00+00:00")
    first = methods["forecast"](minutes, working, decision, 3, 6, 2)
    minute_bars.loc[
        minute_bars["DateTime_UTC"] >= decision,
        ["open", "high", "low", "close"],
    ] = 5000
    changed_minutes, changed_working = methods["prepare_minutes"](minute_bars, 3)
    second = methods["forecast"](changed_minutes, changed_working, decision, 3, 6, 2)
    assert first[0] == second[0]
    pd.testing.assert_frame_equal(first[1], second[1])


def test_current_close_changes_price_but_not_fitted_returns(methods, minute_bars):
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    decision = pd.Timestamp("2026-01-01 00:19:00+00:00")
    reference, sample = methods["forecast"](minutes, working, decision, 3, 6, 2)
    minute_bars.loc[18, ["open", "high", "low", "close"]] = 5000
    changed_minutes, changed_working = methods["prepare_minutes"](minute_bars, 3)
    changed_reference, changed_sample = methods["forecast"](
        changed_minutes, changed_working, decision, 3, 6, 2
    )
    assert reference == 118
    assert changed_reference == 5000
    pd.testing.assert_frame_equal(sample, changed_sample)
    assert reference * (1 + sample["close"].mean()) != changed_reference * (1 + sample["close"].mean())


def test_distribution_updates_at_next_working_candle(methods, minute_bars):
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    _, previous = methods["forecast"](minutes, working, "2026-01-01 00:20+00:00", 3, 6, 2)
    reference, next_sample = methods["forecast"](
        minutes, working, "2026-01-01 00:21+00:00", 3, 6, 2
    )
    assert reference == 120
    assert previous["end"].max() == pd.Timestamp("2026-01-01 00:18+00:00")
    assert next_sample["end"].max() == pd.Timestamp("2026-01-01 00:21+00:00")


def test_missing_latest_m1_does_not_use_stale_reference(methods, minute_bars):
    minutes, working = methods["prepare_minutes"](minute_bars.drop(index=19), 3)
    with pytest.raises(ValueError, match="latest completed M1 reference"):
        methods["forecast"](minutes, working, "2026-01-01 00:20+00:00", 3, 6, 2)


def test_realized_extremes_use_only_remaining_path(methods, minute_bars):
    minute_bars.loc[18, "high"] = 1000
    minutes, _ = methods["prepare_minutes"](minute_bars, 3)
    actual = methods["realized"](minutes, "2026-01-01 00:19+00:00", 3, 2, 118)
    assert actual["high"] == pytest.approx(125 / 118 - 1)
    assert actual["low"] == pytest.approx(117 / 118 - 1)
    assert actual["close"] == pytest.approx(123 / 118 - 1)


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
    minute_bars.loc[3:5, ["open", "high", "low", "close"]] = [80, 81, 79, 80]
    minutes, working = methods["prepare_minutes"](minute_bars, 3)
    _, sample = methods["forecast"](
        minutes, working, "2026-01-01 00:19:00+00:00", 3, 6, 1
    )
    first = sample.iloc[0]
    assert first["high"] == pytest.approx(81 / 102 - 1)
    assert first["low"] == pytest.approx(79 / 102 - 1)
    assert first["close"] == pytest.approx(80 / 102 - 1)


@pytest.fixture
def explorer(methods):
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == "explorer-functions")
    exec(compile("".join(source), str(NOTEBOOK), "exec"), methods)
    return methods


def test_explorer_uses_clicked_close_and_keeps_future_out_of_fit(explorer, minute_bars):
    minutes, working = explorer["prepare_minutes"](minute_bars, 3)
    bars = explorer["explorer_bars"](minute_bars, minutes, working, 3)
    result = explorer["explorer_payload"](bars, minutes, working, 3, 0, 9, 10, 2)
    assert bars.iloc[0]["open"] == 100
    assert bars.iloc[0]["volume"] == 6
    assert result["decision"] == "2026-01-01T00:30:00+00:00"
    assert result["reference"] == 129
    assert result["scores"]["high"]["actual"] == pytest.approx(137)
    assert result["scores"]["low"]["actual"] == pytest.approx(128)
    assert result["samples"] == 8
    for histogram in result["histograms"].values():
        assert sum(histogram["probability"]) == pytest.approx(1)

    changed = minute_bars.copy()
    changed.loc[30:, ["open", "high", "low", "close"]] = 5000
    changed_minutes, changed_working = explorer["prepare_minutes"](changed, 3)
    changed_bars = explorer["explorer_bars"](changed, changed_minutes, changed_working, 3)
    updated = explorer["explorer_payload"](changed_bars, changed_minutes, changed_working, 3, 0, 9, 10, 2)
    assert result["histograms"] == updated["histograms"]
    assert updated["scores"]["high"]["inside"] is False
    assert updated["scores"]["high"]["color"] == "rgb(220,35,40)"


def test_explorer_reports_unavailable_outcomes_and_invalid_windows(explorer, minute_bars):
    minutes, working = explorer["prepare_minutes"](minute_bars, 3)
    bars = explorer["explorer_bars"](minute_bars, minutes, working, 3)
    missing = explorer["explorer_payload"](bars, minutes, working, 3, 0, 11, 10, 2)
    assert "incomplete" in missing["message"]
    assert "scores" not in missing
    invalid = explorer["explorer_payload"](bars, minutes, working, 3, 0, 9, 10, 10)
    assert "M must exceed N" in invalid["message"]
    with pytest.raises(ValueError, match="visible history"):
        explorer["explorer_payload"](bars, minutes, working, 3, 0, 12, 10, 2)


def test_explorer_window_preserves_timestamps_and_selection_across_gap(explorer):
    timestamps = pd.date_range("2026-01-01", periods=600, freq="min", tz="UTC").to_series(
        index=range(600)
    )
    timestamps.loc[300:] += pd.Timedelta(days=2)
    raw = pd.DataFrame(
        {"DateTime_UTC": timestamps, "open": 100, "high": 101, "low": 99,
         "close": 100, "volume": 1}
    )
    minutes, working = explorer["prepare_minutes"](raw, 3)
    bars = explorer["explorer_bars"](raw, minutes, working, 3)
    result = explorer["explorer_payload"](bars, minutes, working, 3, 70, 101, 10, 2)
    assert len(result["x"]) == 60
    assert pd.Timestamp(result["x"][30]) - pd.Timestamp(result["x"][29]) == pd.Timedelta(
        days=2, minutes=3
    )
    assert result["selected"] == 31
    assert pd.Timestamp(result["decision"]) == bars.index[101] + pd.Timedelta(minutes=3)


def test_explorer_score_handles_constant_distribution(explorer):
    score = explorer["explorer_score"]
    values = pd.Series([5.0, 5.0])
    assert score(values, 5)["color"] == "rgb(0,160,40)"
    assert score(values, 6)["color"] == "rgb(220,35,40)"
    assert score(values, 6)["inside"] is False


def test_colab_callback_returns_json_mime(monkeypatch, explorer, minute_bars):
    import sys
    import types

    import IPython.display

    callbacks = {}
    colab = types.ModuleType("google.colab")
    colab.output = types.SimpleNamespace(register_callback=callbacks.__setitem__)
    google = types.ModuleType("google")
    google.colab = colab
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    monkeypatch.setattr(IPython.display, "display", lambda value: None)
    minutes, working = explorer["prepare_minutes"](minute_bars, 3)
    explorer.update(raw=minute_bars, minutes=minutes, working=working, TIMEFRAME_MINUTES=3,
                    HISTOGRAM_BINS=25)
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == "interactive-explorer")
    exec(compile("".join(source), str(NOTEBOOK), "exec"), explorer)
    result = callbacks["forecast.explorer"](0, 9, 10, 2)
    assert result._repr_json_()[0] == result.data
    json.dumps(result.data, allow_nan=False)
    assert result.data["scores"]["high"]["actual"] == pytest.approx(137)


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
            if cell["cell_type"] != "code" or cell["id"] == "interactive-explorer":
                continue
            exec(compile("".join(cell["source"]), str(NOTEBOOK), "exec"), namespace)
            if cell["id"] == "config":
                namespace.update(
                    TIMEFRAME_MINUTES=3, HISTORY_CANDLES=6, HORIZON_CANDLES=2,
                    OFFSET_MINUTES=1, AS_OF="2026-01-01 00:31+00:00",
                    BACKTEST_DECISIONS=3, display=lambda value: None,
                )
        assert len(namespace["evaluation"]) == 3
        assert len(namespace["fig"].axes) == 3
        assert len(namespace["partial_prices"]) == 2
        assert namespace["partial_prices"]["reference"].iloc[-1] == namespace["reference"]
        assert downloads == [(namespace["DATA_URL"], namespace["data_path"])]
        assert not namespace["data_path"].exists()
        for ax in namespace["fig"].axes:
            assert sum(patch.get_height() for patch in ax.patches) == pytest.approx(1)
    finally:
        plt.close("all")
