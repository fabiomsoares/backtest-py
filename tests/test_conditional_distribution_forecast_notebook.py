import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


NOTEBOOK = Path(__file__).resolve().parents[1] / "examples/analysis/conditional_distribution_forecast.ipynb"


@pytest.fixture
def methods():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    namespace = {"np": np, "pd": pd}
    for cell_id in ("forecast-functions", "playground-functions"):
        source = next(cell["source"] for cell in notebook["cells"] if cell["id"] == cell_id)
        exec(compile("".join(source), str(NOTEBOOK), "exec"), namespace)
    return namespace


@pytest.fixture
def bars():
    i = np.arange(40, dtype=float)
    close = 100 + i / 3 + np.sin(i)
    open_ = close + np.cos(i) / 3
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + 1,
            "low": np.minimum(open_, close) - 1,
            "close": close,
            "volume": i + 1,
        },
        index=pd.date_range("2026-01-01", periods=len(i), freq="15min", tz="UTC"),
    )


def test_exact_ranking_history_and_outcomes(methods, bars):
    query, m, n, history = 30, 3, 2, 20
    reference, matches, eligible = methods["conditional_forecast"](
        bars, 15, query, m, n, history, 30, chunk_size=2
    )
    ohlc = bars[["open", "high", "low", "close"]].to_numpy()
    query_vector = np.r_[(ohlc[query - m:query] / reference - 1).ravel(),
                         ohlc[query, 0] / reference - 1]
    expected = []
    for j in range(query - history + m, query - n + 1):
        anchor = ohlc[j - 1, 3]
        vector = np.r_[(ohlc[j - m:j] / anchor - 1).ravel(), ohlc[j, 0] / anchor - 1]
        expected.append((np.linalg.norm(vector - query_vector), j))
    expected.sort()
    assert eligible == len(expected) == 16
    assert matches["index"].tolist() == [j for _, j in expected]
    np.testing.assert_allclose(matches["distance"], [distance for distance, _ in expected])
    assert (matches["outcome_end"] <= bars.index[query]).all()
    for row in matches.itertuples():
        future = bars.iloc[row.index:row.index + n]
        anchor = bars["close"].iloc[row.index - 1]
        assert row.high == pytest.approx(future["high"].max() / anchor - 1)
        assert row.low == pytest.approx(future["low"].min() / anchor - 1)
        assert row.close == pytest.approx(future["close"].iloc[-1] / anchor - 1)


def test_future_ohlc_does_not_change_matches_but_query_open_is_a_feature(methods, bars):
    search = methods["conditional_forecast"]
    first = search(bars, 15, 30, 3, 2, 25, 50)
    changed = bars.copy()
    changed.iloc[30:, changed.columns.get_indexer(["high", "low", "close"])] = 5000
    second = search(changed, 15, 30, 3, 2, 25, 50)
    pd.testing.assert_frame_equal(first[1], second[1])
    changed.iloc[30, changed.columns.get_loc("open")] *= 1.1
    third = search(changed, 15, 30, 3, 2, 25, 50)
    assert not np.allclose(first[1]["distance"], third[1]["distance"])


def test_missing_intervals_do_not_exclude_candles(methods, bars):
    bars = bars.drop(bars.index[15])
    query, m, n = 30, 3, 3
    _, matches, eligible = methods["conditional_forecast"](bars, 15, query, m, n, 30, 100)
    assert set(matches["index"]) == set(range(m, query - n + 1))
    assert eligible == len(matches)
    methods["conditional_forecast"](bars, 15, 16, m, n, 16, 5)
    assert methods["realized_outcome"](bars, 13, 3) is not None
    assert len(methods["pattern_payload"](bars, 15, 3, 3)["close"]) == 6


def test_only_confirmed_data_holes_are_reported_as_such(methods):
    def session(day, start="12:00", periods=12):
        return pd.date_range(f"{day} {start}", periods=periods, freq="5min", tz="UTC")

    reference = session("2026-03-02").append([
        session("2026-03-03"), session("2026-03-05"), session("2026-03-11")])
    present = reference.delete([6, 7, 8, 10, 15, 16])  # empty slot, auction, partial slot
    bars = pd.DataFrame(index=present)
    holes = methods["find_data_holes"](bars, 5, reference[::3])
    assert holes[["first_after", "confirmed"]].values.tolist() == [
        [reference[9], True],   # a whole M15 slot is absent
        [reference[17], False], # intraday, but the M15 slot still has data
        [reference[36], True],  # three weekdays absent; one absent day is a holiday
    ]
    assert methods["find_data_holes"](bars, 5)["confirmed"].tolist() == [False, False, True]


def test_windows_crossing_confirmed_holes_are_skipped(methods, bars):
    bars["hole_before"] = False
    bars.loc[bars.index[15], "hole_before"] = True
    query, m, n = 30, 3, 3
    _, matches, _ = methods["conditional_forecast"](bars, 15, query, m, n, 30, 100)
    # A candidate j uses rows j-m..j+n-1; the hole lies between rows 14 and 15.
    assert set(matches["index"]) == set(range(m, query - n + 1)) - set(range(13, 18))
    assert methods["realized_outcome"](bars, 13, 3) is None
    assert methods["realized_outcome"](bars, 15, 3) is None
    assert methods["realized_outcome"](bars, 12, 3) is not None
    assert methods["realized_outcome"](bars, 16, 3) is not None
    payload = methods["playground_payload"](bars, 15, 0, 15, 3, 3, 40, 5, 0)
    assert "missing data inside the query context" in payload["message"]


def test_embargo_and_empty_candidates_are_explicit(methods, bars):
    _, matches, eligible = methods["conditional_forecast"](bars, 15, 30, 2, 2, 15, 100, embargo=3)
    assert len(matches) == eligible < 100
    assert (matches["index"] + 2 <= 30 - 3).all()
    with pytest.raises(ValueError, match="No complete"):
        methods["conditional_forecast"](bars, 15, 30, 2, 2, 15, 5, embargo=30)
    with pytest.raises(ValueError, match="history >= M"):
        methods["conditional_forecast"](bars, 15, 30, 5, 2, 6, 5)


def test_extremes_exclude_reference_and_actual_needs_full_horizon(methods, bars):
    bars.loc[bars.index[29], ["open", "high", "low", "close"]] = [100, 100, 100, 100]
    bars.loc[bars.index[30], ["open", "high", "low", "close"]] = [80, 85, 79, 82]
    bars.loc[bars.index[31], ["open", "high", "low", "close"]] = [82, 88, 81, 87]
    actual = methods["realized_outcome"](bars, 30, 2)
    assert actual == pytest.approx({"high": -0.12, "low": -0.21, "close": -0.13})
    assert methods["realized_outcome"](bars, 39, 2) is None
    _, matches, _ = methods["conditional_forecast"](bars, 15, 36, 1, 2, 20, 100)
    sample = matches[matches["index"] == 30].iloc[0]
    assert sample[["high", "low", "close"]].to_numpy(dtype=float) == pytest.approx(
        [-0.12, -0.21, -0.13]
    )


def test_playground_payload_includes_ranked_patterns_and_unavailable_actual(methods, bars):
    payload = methods["playground_payload"](bars, 15, 0, 29, 3, 2, 25, 4, 0)
    assert len(payload["matches"]) == 4
    # Three context candles followed by the two candles from the decision on.
    assert len(payload["query_pattern"]["open"]) == 5
    match = payload["matches"][0]["pattern"]
    assert len(match["high"]) == 5
    assert max(match["high"][3:]) == pytest.approx(payload["matches"][0]["high"] * 100)
    assert payload["actual"] is not None
    expected_open = (bars["open"].iloc[30] / bars["close"].iloc[29] - 1) * 100
    assert payload["query_pattern"]["next_open"] == pytest.approx(expected_open)
    assert [item["distance"] for item in payload["matches"]] == sorted(
        item["distance"] for item in payload["matches"]
    )
    last = methods["playground_payload"](bars, 15, 0, 38, 3, 2, 25, 4, 0)
    assert last["actual"] is None
    missing = methods["playground_payload"](bars, 15, 0, 39, 3, 2, 25, 4, 0)
    assert "known next open" in missing["message"]


def test_band_is_calibrated_jointly_and_scores_breaches(methods, bars):
    reference, matches, _ = methods["conditional_forecast"](bars, 15, 36, 3, 3, 36, 30)
    band = methods["confidence_band"](bars, matches, reference, 36, 3, coverage=0.8)
    inside = 0
    for j in matches["index"]:
        future, anchor = bars.iloc[j:j + 3], bars["close"].iloc[j - 1]
        highs = reference * future["high"].cummax().to_numpy() / anchor
        lows = reference * future["low"].cummin().to_numpy() / anchor
        inside += bool(
            (highs <= band["upper"] + 1e-9).all() and (lows >= band["lower"] - 1e-9).all()
        )
    assert inside >= np.ceil(0.8 * (len(matches) + 1))
    assert inside >= band["inside"]
    assert (np.diff(band["upper"]) >= 0).all() and (np.diff(band["lower"]) <= 0).all()
    top = bars["high"].iloc[36:39].max()
    breach = methods["band_breaches"](
        bars, 36, np.full(3, top - 2), np.full(3, bars["low"].iloc[36:39].min())
    )
    assert breach["high"] == pytest.approx(2)
    assert breach["low"] == 0
    with pytest.raises(ValueError, match="increase K"):
        methods["confidence_band"](bars, matches.head(18), reference, 36, 3)


def test_coverage_check_counts_past_paths(methods, bars):
    check = methods["band_coverage"](bars, 15, 2, 2, 30, 8, 0, coverage=0.8, samples=4)
    assert check["evaluated"] == 4
    assert check["inside"] <= min(check["high_inside"], check["low_inside"])


def test_payload_reserves_forecast_slots_beyond_the_data(methods, bars):
    payload = methods["playground_payload"](bars, 15, 0, 38, 3, 3, 30, 20, 0)
    assert payload["x"][-2:] == ["next +1", "next +2"]
    assert payload["close"][-2:] == [None, None]
    assert payload["forecast_from"] == 39
    assert payload["scores"] == {}
    past = methods["playground_payload"](bars, 15, 0, 29, 3, 2, 25, 4, 0)
    assert set(past["scores"]) == {"high", "low", "close"}
    assert sum(past["histograms"]["high"]["probability"]) == pytest.approx(1)
    assert past["cone"] is None and "increase K" in past["cone_message"]


def test_prepare_bars_checks_alignment_and_excludes_final_row(methods, bars):
    raw = bars.rename_axis("DateTime_UTC").reset_index().rename(
        columns={name: name.title() for name in bars.columns}
    )
    prepared = methods["prepare_bars"](raw, 15)
    pd.testing.assert_frame_equal(prepared, bars.iloc[:-1], check_names=False, check_freq=False)
    bad = raw.copy()
    bad.loc[0, "DateTime_UTC"] += pd.Timedelta(minutes=5)
    with pytest.raises(ValueError, match="align"):
        methods["prepare_bars"](bad, 15)
    bad = raw.copy()
    bad.loc[0, "High"] = bad.loc[0, "Low"] - 1
    with pytest.raises(ValueError, match="invalid OHLC"):
        methods["prepare_bars"](bad, 15)
