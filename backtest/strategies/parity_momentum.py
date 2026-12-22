"""M15 momentum example with local day/hour-dependent entry orders."""

from dataclasses import replace
from datetime import tzinfo
from decimal import Decimal
from typing import Iterable

from backtest.models.simulation import ActionType, Algorithm, AlgorithmState, TradingAction


class ParityMomentumAlgorithm(Algorithm):
    """Choose direction from local day parity and entry type from local hour parity."""

    name = "parity-momentum"
    cancel_pending_on_fill = True

    def __init__(
        self, timezone: tzinfo, entry_offset: Decimal, stop_distance: Decimal, take_distance: Decimal
    ) -> None:
        if not isinstance(timezone, tzinfo):
            raise ValueError("timezone must be a tzinfo")
        for value in (entry_offset, stop_distance, take_distance):
            if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
                raise ValueError("entry, stop and take distances must be positive finite Decimals")
        self.timezone = timezone
        self.entry_offset = entry_offset
        self.stop_distance = stop_distance
        self.take_distance = take_distance

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        if state.positions:
            return ()
        local = state.timestamp.astimezone(self.timezone)
        if local.day % 2 == 0 and state.current_bar.close > state.current_bar.open:
            side = 1
        elif local.day % 2 == 1 and state.current_bar.close < state.current_bar.open:
            side = -1
        else:
            return ()
        return (
            TradingAction(
                ActionType.OPEN,
                volume=Decimal(str(state.parameters["volume"])),
                side=side,
                metadata={"parity_limit": local.hour % 2 == 0},
            ),
        )

    def prepare_order(self, action: TradingAction, open_price: Decimal) -> TradingAction:
        if action.metadata["parity_limit"]:
            return replace(action, limit_price=open_price - action.side * self.entry_offset)
        return action

    def prepare_fill(self, action: TradingAction, fill_price: Decimal) -> TradingAction:
        return replace(
            action,
            stop_loss=fill_price - action.side * self.stop_distance,
            take_profit=fill_price + action.side * self.take_distance,
        )
