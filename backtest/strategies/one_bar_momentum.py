"""Simple market-order signal logic for completed bars."""

from decimal import Decimal, InvalidOperation
from typing import Iterable

from backtest.core.market_clock import bar_completed_at
from backtest.models.simulation import ActionType, Algorithm, AlgorithmState, TradingAction


class OneBarMomentumAlgorithm(Algorithm):
    """Buy after an up bar and close after the next completed bar."""

    name = "one-bar-momentum"

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        if state.timestamp.tzinfo is None or state.timestamp.utcoffset() is None:
            raise ValueError("algorithm timestamps must be timezone-aware")
        if state.timestamp < bar_completed_at(state.current_bar):
            raise ValueError("one-bar momentum requires a completed bar")

        try:
            volume = Decimal(str(state.parameters.get("volume", "1")))
        except InvalidOperation as exc:
            raise ValueError("volume must be a positive finite number") from exc
        if not volume.is_finite() or volume <= 0:
            raise ValueError("volume must be a positive finite number")
        binding_id = state.parameters["binding_id"]
        positions = [
            position
            for position in state.positions
            if position.broker_id == state.broker_id
            and position.pair_code == state.pair.pair_code
            and position.algorithm_id in (binding_id, "netting")
        ]
        if positions:
            return tuple(
                TradingAction(
                    ActionType.CLOSE,
                    volume=abs(position.signed_volume),
                    position_id=position.id,
                )
                for position in positions
            )
        if state.current_bar.close <= state.current_bar.open:
            return ()
        return (TradingAction(ActionType.OPEN, volume=volume, side=1),)
