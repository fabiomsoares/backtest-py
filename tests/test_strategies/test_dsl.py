from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backtest.models.market_data import BarData, TimeFrame, TimeUnit
from backtest.models.simulation import ActionType, OrderType
from backtest.strategies.dsl import AlgorithmDSL, DSLValidationError
from backtest.strategies.dsl_algorithm import DSLAlgorithm


def test_dsl_evaluates_a_bar_condition_into_a_typed_command():
    program = AlgorithmDSL("""def on_bar(bar, state):
    if bar.close > bar.open and not state.positions:
        createPosition(size=1, direction=LONG, price=bar.close, limit=LIMIT, stop=None, take=None)
""")
    bar = BarData(
        "WIN$N",
        TimeFrame(TimeUnit.MINUTE, 1),
        datetime(2025, 1, 1),
        Decimal("100"),
        Decimal("102"),
        Decimal("99"),
        Decimal("101"),
        Decimal("10"),
    )

    commands = program.evaluate(bar, SimpleNamespace(current_bar=bar, positions=()))

    assert len(commands) == 1
    assert commands[0].name == "createPosition"
    assert commands[0].arguments == {
        "size": Decimal("1"),
        "direction": "LONG",
        "price": Decimal("101"),
        "limit": "LIMIT",
        "stop": None,
        "take": None,
    }


@pytest.mark.parametrize(
    "source",
    [
        "import os",
        "def on_bar(bar, state):\n    __import__('os')",
        "def on_bar(bar, state):\n    createPosition(size=1, unexpected=2)",
        "def on_bar(bar, state):\n    while True:\n        pass",
    ],
)
def test_dsl_rejects_unsupported_or_unsafe_syntax(source):
    with pytest.raises(DSLValidationError):
        AlgorithmDSL(source)


def test_dsl_exposes_timeframe_references_for_the_runner():
    program = AlgorithmDSL("""def on_bar(bar, state):
    if state.timeframes["5m"].close > bar.open:
        pass
""")

    assert program.timeframe_references == {"5m": 5}


@pytest.mark.parametrize(
    ("order_type", "expected"),
    [
        ("LIMIT", OrderType.LIMIT),
        ("STOP", OrderType.STOP),
        ("LIMITSTOP", OrderType.LIMITSTOP),
    ],
)
def test_dsl_maps_priced_actions_to_explicit_order_types(order_type, expected):
    source = (
        "def on_bar(bar, state):\n"
        "    createPosition(size=1, direction=LONG, price=100, limit={})\n".format(order_type)
    )
    bar = BarData(
        "WIN",
        TimeFrame(TimeUnit.MINUTE, 1),
        datetime(2025, 1, 1),
        Decimal("100"),
        Decimal("101"),
        Decimal("99"),
        Decimal("101"),
    )
    algorithm = DSLAlgorithm(source)

    action = tuple(algorithm.on_bar(SimpleNamespace(current_bar=bar, positions=())))[0]

    assert action.limit_price == Decimal("100")
    assert action.order_type == expected


def test_dsl_market_action_ignores_limit_type_when_price_is_null():
    algorithm = DSLAlgorithm("""def on_bar(bar, state):
    createPosition(size=1, direction=LONG, limit=LIMIT)
""")
    bar = BarData(
        "WIN",
        TimeFrame(TimeUnit.MINUTE, 1),
        datetime(2025, 1, 1),
        Decimal("100"),
        Decimal("101"),
        Decimal("99"),
        Decimal("101"),
    )

    action = tuple(algorithm.on_bar(SimpleNamespace(current_bar=bar, positions=())))[0]

    assert action.limit_price is None
    assert action.order_type is None


def test_dsl_priced_action_requires_an_explicit_order_type():
    source = """def on_bar(bar, state):
    createPosition(size=1, direction=LONG, price=100)
"""

    with pytest.raises(DSLValidationError, match="priced actions require limit"):
        AlgorithmDSL(source)


def test_cancel_position_maps_to_close_at_the_next_market_open():
    identifier = uuid4()
    algorithm = DSLAlgorithm("""def on_bar(bar, state):
    if state.positions:
        cancelPosition(positionId=state.positions[0].id, size=1)
""")
    bar = BarData(
        "WIN",
        TimeFrame(TimeUnit.MINUTE, 1),
        datetime(2025, 1, 1),
        Decimal("100"),
        Decimal("101"),
        Decimal("99"),
        Decimal("101"),
    )

    action = tuple(
        algorithm.on_bar(
            SimpleNamespace(
                current_bar=bar,
                positions=(SimpleNamespace(id=identifier, signed_volume=Decimal("1")),),
            )
        )
    )[0]

    assert action.action_type == ActionType.CLOSE
    assert action.position_id == identifier
