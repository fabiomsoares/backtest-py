import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


NOTEBOOK = Path(__file__).resolve().parents[1] / "examples/analysis/channel_profile.ipynb"


@pytest.fixture
def methods():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    namespace = {"np": np, "pd": pd}
    for cell_id in ("profile-functions", "explorer-functions"):
        source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == cell_id)
        exec(compile("".join(source), str(NOTEBOOK), "exec"), namespace)
    return namespace


@pytest.fixture
def bars():
    return pd.DataFrame(
        {
            "open": [100.0, 110.0, 120.0, 500.0],
            "high": [120.0, 130.0, 120.0, 600.0],
            "low": [100.0, 110.0, 120.0, 400.0],
            "close": [110.0, 125.0, 120.0, 550.0],
            "volume": [10.0, 20.0, 5.0, 999.0],
        },
        index=pd.date_range("2026-01-05 12:00", periods=4, freq="5min", tz="UTC"),
    )


def test_level_histograms_count_context_price_levels(methods, bars):
    edges, counts = methods["level_histograms"](methods["context_window"](bars, 2, 3), 10)
    np.testing.assert_array_equal(edges, [100, 110, 120, 130, 140])
    np.testing.assert_array_equal(counts["high"], [0, 0, 2, 1])
    np.testing.assert_array_equal(counts["low"], [1, 1, 1, 0])
    np.testing.assert_array_equal(counts["open"], [1, 1, 1, 0])
    np.testing.assert_array_equal(counts["close"], [0, 1, 2, 0])


def test_volume_profile_gives_each_candle_an_area_equal_to_its_volume(methods, bars):
    edges, contributions = methods["volume_profile"](bars.iloc[:3], 5)
    total = contributions.sum(axis=0)

    def at(price):
        return total[np.searchsorted(edges, price) - 1]

    assert (edges[0], edges[-1]) == (97.5, 132.5)
    np.testing.assert_allclose((contributions * np.diff(edges)).sum(axis=1), [10, 20, 5])
    assert at(105) == pytest.approx(10 / 25)
    assert at(115) == pytest.approx(10 / 25 + 20 / 25)
    assert at(120) == pytest.approx(10 / 25 + 20 / 25 + 5 / 5)  # flat candle is one tick high
    assert at(128) == pytest.approx(20 / 25)
    grouped = methods["age_groups"](contributions, 2)
    np.testing.assert_allclose(grouped.sum(axis=0), total)


@pytest.mark.parametrize("mode", ["levels", "volume"])
def test_payload_profiles_ignore_the_next_and_later_candles(methods, bars, mode):
    key = "levels" if mode == "levels" else "volume_profile"
    first = methods["profile_payload"](bars, mode, 0, 2, 3, 10)
    changed = bars.copy()
    changed.iloc[3] = [900, 950, 850, 900, 1]
    second = methods["profile_payload"](changed, mode, 0, 2, 3, 10)
    assert first[key] == second[key]
    assert (first["close_price"], first["next_open"]) == (120, 500)


def test_payload_keeps_context_visible_and_reports_short_history(methods, bars):
    payload = methods["profile_payload"](bars, "levels", 2, None, 3, 10, visible=1)
    assert payload["start"] == 0
    assert payload["selected"] == 2
    assert len(payload["x"]) == 4  # context plus the next open's candle
    short = methods["profile_payload"](bars, "levels", 0, 1, 3, 10)
    assert "levels" not in short
    assert short["message"] == "Not enough earlier candles for this M."
