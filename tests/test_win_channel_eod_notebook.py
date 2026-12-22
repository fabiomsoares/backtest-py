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
    if isinstance(source, list):
        source = "".join(source)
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


@pytest.fixture
def grid(study):
    path = Path(__file__).resolve().parents[1] / "examples" / "win_channel_eod_study.ipynb"
    notebook = json.loads(path.read_text(encoding="utf-8"))
    source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == "grid-functions")
    if isinstance(source, list):
        source = "".join(source)
    exec(compile(source, str(path), "exec"), study)
    return study["summarize_grid"]


def test_parallel_grid_matches_single_queries(study, grid, bars):
    lookbacks = [1, 2, 20]
    scores = [1.95, 2.0, 2.05, 100.0]
    dataset = study["compile_study"](bars, lookbacks, time(16, 30), time(17, 0), time(17, 30))
    result = grid(
        bars, lookbacks, scores, 0.05, time(16, 30), time(16, 30), time(17, 0),
        time(17, 30), workers=2,
    )
    assert len(result) == len(lookbacks) * len(scores)
    for _, row in result.iterrows():
        if row["lookback"] not in dataset["lookback"].values:
            assert row["occurrences"] == 0
            assert pd.isna(row["low_expectation"])
            continue
        matches = study["select_observations"](
            dataset, row["lookback"], row["score"], 0.05, time(16, 30)
        )
        assert row["occurrences"] == len(matches)
        for column, metric in [
            ("low_change", "low_expectation"), ("high_change", "high_expectation"),
            ("low_change", "low_std"), ("high_change", "high_std"),
        ]:
            expected = matches[column].mean() if metric.endswith("expectation") else matches[column].std()
            if pd.isna(expected):
                assert pd.isna(row[metric])
            else:
                assert row[metric] == pytest.approx(expected)


def test_grid_applies_both_date_filters_and_validates_workers(grid, bars):
    args = (bars, [2], [2.0], 0.0, time(16, 30), time(16, 30), time(17, 0), time(17, 30))
    result = grid(*args, start_date="2026-12-01", query_end_date="2026-12-17", workers=1)
    assert result.loc[0, "occurrences"] == 0
    with pytest.raises(ValueError, match="Workers"):
        grid(*args, workers=0)


@pytest.fixture
def plot_grid_heatmaps():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path = Path(__file__).resolve().parents[1] / "examples" / "win_channel_eod_study.ipynb"
    notebook = json.loads(path.read_text(encoding="utf-8"))
    source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == "heatmap-functions")
    namespace = {"np": np, "plt": plt}
    exec(compile("".join(source), str(path), "exec"), namespace)
    return namespace["plot_grid_heatmaps"]


def test_heatmaps_encode_expectation_spread_and_count(plot_grid_heatmaps):
    import matplotlib.colors as colors
    import matplotlib.pyplot as plt

    grid = pd.DataFrame(
        {
            "lookback": [10] * 5,
            "score": [-1, -0.5, 0, 0.5, 1],
            "occurrences": [2, 10, 5, 1, 0],
            "low_expectation": [-10, -10, -5, -8, np.nan],
            "high_expectation": [10, 10, 15, 12, np.nan],
            "low_std": [0, 100, 50, np.nan, np.nan],
            "high_std": [0, 100, 50, np.nan, np.nan],
        }
    )
    fig, axes = plot_grid_heatmaps(grid)
    try:
        for ax, hue in zip(axes, [0, 1 / 3]):
            rgba = np.asarray(ax.images[0].get_array())
            hsv = colors.rgb_to_hsv(rgba[..., :3])
            assert hsv[0, 0, 0] == pytest.approx(hue)
            assert hsv[0, 0, 1] > hsv[1, 0, 1]
            assert hsv[2, 0, 2] > hsv[0, 0, 2]
            assert rgba[0, 0, 3] < rgba[1, 0, 3]
            assert rgba[4, 0, 3] == 0
            assert hsv[3, 0, 1] == 0
            assert ax.collections[0].get_offsets().shape[0] == 1
    finally:
        plt.close(fig)


def test_heatmaps_accept_grid_with_no_matches(plot_grid_heatmaps):
    import matplotlib.pyplot as plt

    grid = pd.DataFrame(
        {
            "lookback": [10], "score": [0], "occurrences": [0],
            "low_expectation": [np.nan], "high_expectation": [np.nan],
            "low_std": [np.nan], "high_std": [np.nan],
        }
    )
    fig, axes = plot_grid_heatmaps(grid)
    try:
        assert all(ax.images[0].get_array()[0, 0, 3] == 0 for ax in axes)
    finally:
        plt.close(fig)


@pytest.mark.parametrize("count", [1, 2])
def test_query_plots_both_distributions_and_reports_raw_statistics(monkeypatch, count):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path = Path(__file__).resolve().parents[1] / "examples" / "win_channel_eod_study.ipynb"
    notebook = json.loads(path.read_text(encoding="utf-8"))
    source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == "query")
    if isinstance(source, list):
        source = "".join(source)
    sample = pd.DataFrame(
        {
            "low_change": [-10, -30][:count],
            "high_change": [20, 40][:count],
            "decision_time": pd.to_datetime(["2026-01-01", "2026-01-02"][:count]),
        }
    )
    displayed = []
    monkeypatch.setattr(plt, "show", lambda: None)
    namespace = {
        "time": time,
        "dataset": sample,
        "select_observations": lambda *args: sample,
        "np": np,
        "plt": plt,
        "display": displayed.append,
    }
    try:
        exec(compile(source, str(path), "exec"), namespace)
        summary = displayed[0]
        assert summary.loc["expectation (mean)", "low_change"] == sample["low_change"].mean()
        assert summary.loc["expectation (mean)", "high_change"] == sample["high_change"].mean()
        if count == 1:
            assert pd.isna(summary.loc["sample standard deviation", "low_change"])
        else:
            assert summary.loc["sample standard deviation", "low_change"] == pytest.approx(
                np.sqrt(200)
            )
        ax = namespace["fig"].axes[0]
        assert len(namespace["fig"].axes) == 1
        assert len(ax.patches) == 60
        assert ax.lines[0].get_xdata()[0] == sample["low_change"].mean()
        assert ax.lines[1].get_xdata()[0] == sample["high_change"].mean()
    finally:
        plt.close(namespace.get("fig"))
