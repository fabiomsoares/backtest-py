from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path

import pytest

from backtest.core.causal_momentum import run_momentum
from backtest.models.simulation import PositionMode
from backtest.validation.scenarios import expected_gross, lifecycle_source, lifecycle_window
from tests.test_core.test_causal_momentum import bar, setup


@pytest.mark.parametrize("mode", [PositionMode.NETTING, PositionMode.HEDGING])
def test_historical_lifecycle_scenario_executes_and_matches_hand_formula(mode):
    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        bar(start + timedelta(minutes=5 * i), str(10000 + 10 * i), str(10001 + 10 * i))
        for i in range(12)
    ]
    from dataclasses import replace
    from backtest.models.market_data import TimeFrame, TimeUnit

    bars = [replace(item, timeframe=TimeFrame(TimeUnit.MINUTE, 5)) for item in bars]
    window = lifecycle_window(bars)
    account, pair, rules, policy = setup()
    result = run_momentum(
        window,
        account,
        pair,
        Decimal("1"),
        rules,
        policy,
        start + timedelta(minutes=60),
        True,
        lifecycle_source(window, mode),
        position_mode=mode,
    )
    actions = [row["action"] for row in result["order_history"]]
    assert actions.count("CANCEL") == 2
    assert actions.count("OPEN") == (4 if mode == PositionMode.HEDGING else 6)
    assert ("SPLIT" in actions) == (mode == PositionMode.HEDGING)
    assert ("MERGE" in actions) == (mode == PositionMode.HEDGING)
    assert any(row["status"] == "cancelled" for row in result["order_history"])
    assert not result["open_positions"]
    actual = sum(Decimal(trade["gross_pnl"]) for trade in result["trades"])
    assert abs(actual - expected_gross(window, mode, rules.tick_size, rules.tick_value)) < Decimal(
        "0.00000001"
    )


def test_notebook_lifecycle_cells_run_without_mt5_exports(capsys):
    from dataclasses import replace
    import pandas as pd
    from backtest.models.market_data import TimeFrame, TimeUnit

    start = datetime(2025, 1, 2, 12, tzinfo=timezone.utc)
    bars = [
        replace(
            bar(start + timedelta(minutes=5 * i), str(10000 + 10 * i), str(10001 + 10 * i)),
            timeframe=TimeFrame(TimeUnit.MINUTE, 5),
        )
        for i in range(12)
    ]
    account, pair, rules, policy = setup()
    account = replace(account, initial_balance=Decimal("100000"))
    namespace = {
        "bars": bars,
        "account": account,
        "pair": pair,
        "rules": rules,
        "tax_policy": policy,
        "Decimal": Decimal,
        "PositionMode": PositionMode,
        "run_momentum": run_momentum,
        "pd": pd,
        "display": lambda value: None,
    }
    notebook_path = Path(__file__).resolve().parents[2] / "examples/win_m5_m15_smoke_colab.ipynb"
    notebook = json.loads(notebook_path.read_text(encoding="utf-8"))
    cells = {cell.get("id"): cell for cell in notebook["cells"]}
    for cell_id in ("lifecycle-setup", "netting-lifecycle", "hedging-lifecycle", "mt5-compare"):
        exec(compile("".join(cells[cell_id]["source"]), cell_id, "exec"), namespace)
    assert not namespace["netting_lifecycle"]["open_positions"]
    assert not namespace["hedging_lifecycle"]["open_positions"]
    assert "SKIPPED" in capsys.readouterr().out
