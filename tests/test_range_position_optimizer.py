import json
from pathlib import Path

import pytest

from api.models.schemas import ZoneInfo
from tests.test_range_position_zones import random_bars

pytest.importorskip("numba")

NOTEBOOK = Path(__file__).parents[1] / "examples" / "win_range_position_optimizer.ipynb"


@pytest.fixture(scope="module")
def optimizer():
    namespace = {}
    # Keep the definitions, not the downloads and grid runs.
    markers = {
        "from datetime import time, timedelta": None,
        "def run_one": None,
        "def engine_trades": "\nsample = ",
    }
    for cell in json.loads(NOTEBOOK.read_text())["cells"]:
        source = "".join(cell["source"])
        for start, end in markers.items():
            if source.startswith(start) or start.startswith("def ") and start in source:
                exec(source[: source.index(end)] if end else source, namespace)
    return namespace


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"threshold": 1.2, "stop": 0, "take": 0},
        {"countertrend": 1, "stop": 100, "take": 100, "max_losses": 3, "max_wins": 3},
        {"cross_only": 1, "threshold": 0.3},
    ],
)
def test_parallel_simulator_matches_engine(optimizer, changes):
    bars = random_bars(seed=3)
    market = optimizer["build_market"](
        bars, "2026-03-09", "2026-04-17", [8], ZoneInfo("America/Sao_Paulo")
    )
    candidate = {**optimizer["CURRENT"], "lookback": 8, **changes}
    assert optimizer["check_against_engine"](candidate, market) > 0

    stats, _ = optimizer["evaluate"]([[candidate[n] for n in optimizer["PARAMS"]]], market)
    trades = optimizer["trades_of"](candidate, market)
    assert stats[0, 1] == len(trades)
    assert stats[0, 0] == pytest.approx(trades.pnl.sum())
