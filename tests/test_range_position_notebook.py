import importlib.util
import json
from datetime import timedelta
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest
import pandas as pd


@pytest.fixture
def cell_source():
    path = Path(__file__).resolve().parents[1] / "examples" / "win_range_position_parity.ipynb"
    notebook = json.loads(path.read_text(encoding="utf-8"))

    def source(marker):
        return next(
            "".join(cell["source"])
            for cell in notebook["cells"]
            if cell["cell_type"] == "code" and marker in "".join(cell["source"])
        )

    return source


def test_colab_bootstrap_installs_without_a_checkout(cell_source, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: object() if name in ("google", "google.colab") else find_spec(name),
    )
    calls = []
    monkeypatch.setattr(subprocess, "check_call", calls.append)
    namespace = {}
    exec(cell_source("GIT_REF ="), namespace)
    assert namespace["IN_COLAB"]
    assert namespace["ROOT"] == tmp_path
    assert len(calls) == 2
    assert calls[0][:4] == [sys.executable, "-m", "pip", "install"]
    assert calls[0][-1].endswith("backtest-py.git@development-refactor")
    assert calls[1][-1] == calls[0][-1]
    assert {"--force-reinstall", "--no-deps", "--no-cache-dir"}.issubset(calls[1])


def test_local_bootstrap_uses_checkout_without_installing(cell_source, monkeypatch, tmp_path):
    (tmp_path / "backtest").mkdir()
    examples = tmp_path / "examples"
    examples.mkdir()
    monkeypatch.chdir(examples)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(subprocess, "check_call", lambda args: pytest.fail("local pip install"))
    monkeypatch.setattr(sys, "path", list(sys.path))
    namespace = {}
    exec(cell_source("GIT_REF ="), namespace)
    assert not namespace["IN_COLAB"]
    assert namespace["ROOT"] == tmp_path
    assert sys.path[0] == str(tmp_path)


def test_import_cell_rejects_an_already_loaded_old_coverage_api(cell_source, monkeypatch, tmp_path):
    from backtest.validation import range_position

    def old_coverage_days(m1, m15, start, end, tz):
        return pd.DataFrame()

    monkeypatch.setattr(range_position, "coverage_days", old_coverage_days)
    namespace = {"ROOT": tmp_path, "IN_COLAB": True}
    with pytest.raises(RuntimeError, match="Restart session"):
        exec(cell_source("INPUT_DIR ="), namespace)
    assert "INPUT_DIR" not in namespace


def install_uploader(monkeypatch, upload):
    google = ModuleType("google")
    colab = ModuleType("google.colab")
    colab.files = SimpleNamespace(upload=upload)
    google.colab = colab
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)


def input_state(tmp_path, colab=True):
    return {
        "Path": Path,
        "ROOT": tmp_path,
        "IN_COLAB": colab,
        "LOG_PATH": tmp_path / "20261230.log",
        "SET_PATH": tmp_path / "rangepositioneav130_c1.set",
    }


def test_colab_upload_accepts_renamed_inputs_and_reuses_them(cell_source, monkeypatch, tmp_path):
    def upload():
        for name in ("tester (1).log", "strategy.SET"):
            (tmp_path / name).write_text("reference", encoding="utf-8")
        return {"tester (1).log": b"reference", "strategy.SET": b"reference"}

    install_uploader(monkeypatch, upload)
    namespace = input_state(tmp_path)
    source = cell_source("if IN_COLAB and")
    exec(source, namespace)
    assert namespace["LOG_PATH"] == tmp_path / "tester (1).log"
    assert namespace["SET_PATH"] == tmp_path / "strategy.SET"
    install_uploader(monkeypatch, lambda: pytest.fail("repeated upload"))
    exec(source, namespace)


def test_missing_or_ambiguous_upload_is_explicit(cell_source, monkeypatch, tmp_path):
    source = cell_source("if IN_COLAB and")
    install_uploader(monkeypatch, lambda: {})
    with pytest.raises(ValueError, match="exactly one .log"):
        exec(source, input_state(tmp_path))
    install_uploader(monkeypatch, lambda: {"one.log": b"", "two.log": b"", "strategy.set": b""})
    with pytest.raises(ValueError, match="exactly one .log"):
        exec(source, input_state(tmp_path))
    with pytest.raises(FileNotFoundError, match="Set LOG_PATH/SET_PATH"):
        exec(source, input_state(tmp_path, colab=False))


@pytest.mark.parametrize(
    "cap,expected", [(None, ["2026-12-01", "2026-12-23", "2026-12-29"]), (1, ["2026-12-01"])]
)
def test_smoke_window_is_inclusive_and_uses_all_eligible_days_unless_capped(
    cell_source, cap, expected
):
    dates = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-23", "2026-12-29", "2026-12-30"]
    namespace = {
        "pd": pd,
        "timedelta": timedelta,
        "TZ": "UTC",
        "SMOKE_DAYS": cap,
        "FIRST_DAY": "2026-12-01",
        "LAST_DAY": "2026-12-29",
        "coverage": pd.DataFrame(
            {
                "day": [pd.Timestamp(day).date() for day in dates],
                "eligible": [True, True, False, True, True, True],
            }
        ),
        "signals": pd.DataFrame(index=pd.to_datetime(dates, utc=True)),
    }
    source = cell_source("if SMOKE_DAYS is not None").split("warmup = ", 1)[0]
    exec(source, namespace)
    assert namespace["chosen"] == [pd.Timestamp(day).date() for day in expected]
    assert namespace["end"] == pd.Timestamp(expected[-1], tz="UTC") + pd.Timedelta(days=1)


def test_smoke_window_rejects_reversed_dates(cell_source):
    namespace = {"pd": pd, "SMOKE_DAYS": None, "FIRST_DAY": "2026-12-29", "LAST_DAY": "2026-12-01"}
    with pytest.raises(ValueError, match="FIRST_DAY must not be after LAST_DAY"):
        exec(cell_source("if SMOKE_DAYS is not None"), namespace)
