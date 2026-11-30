"""Causal SMA algorithm for the simulation engine."""

from decimal import Decimal
from typing import Iterable

from backtest.models.simulation import (
    ActionType,
    Algorithm,
    AlgorithmState,
    TradingAction,
)


class SimpleMovingAverageAlgorithm(Algorithm):
    """Long-only SMA crossover with one position for this binding."""

    name = "simple-moving-average"

    def __init__(self, fast_window: int = 10, slow_window: int = 30) -> None:
        if fast_window <= 0 or slow_window <= fast_window:
            raise ValueError("windows must satisfy 0 < fast_window < slow_window")
        self.fast_window = fast_window
        self.slow_window = slow_window

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        own_positions = [
            position
            for position in state.positions
            if position.broker_id == state.broker_id
            and position.pair_code == state.pair.pair_code
            and (
                position.algorithm_id == state.parameters.get("binding_id")
                or position.algorithm_id == "netting"
            )
        ]
        closes = [float(bar.close) for bar in state.history[-self.slow_window :]]
        if len(closes) < self.slow_window:
            return ()

        fast = sum(closes[-self.fast_window :]) / self.fast_window
        slow = sum(closes) / self.slow_window
        volume = Decimal(str(state.parameters.get("volume", "1")))
        if fast > slow and not own_positions:
            return (
                TradingAction(
                    action_type=ActionType.OPEN,
                    volume=volume,
                    side=1,
                ),
            )
        if fast <= slow and own_positions:
            position = own_positions[0]
            return (
                TradingAction(
                    action_type=ActionType.CLOSE,
                    volume=abs(position.signed_volume),
                    position_id=position.id,
                ),
            )
        return ()

