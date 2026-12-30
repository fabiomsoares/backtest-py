import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest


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
    assert len(calls) == 1
    assert calls[0][:4] == [sys.executable, "-m", "pip", "install"]
    assert calls[0][-1].endswith("backtest-py.git@development-refactor")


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
