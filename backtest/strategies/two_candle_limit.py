"""Two-candle pullback strategy for limit-order smoke tests."""

from decimal import Decimal
from typing import Iterable

from backtest.models.simulation import ActionType, Algorithm, AlgorithmState, TradingAction


class TwoCandleLimitAlgorithm(Algorithm):
    """Buy a pullback after two up candles; sell a rally after two down candles."""

    name = "two-candle-limit"

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        if len(state.history) < 2:
            return ()
        binding_id = state.parameters["binding_id"]
        if any(
            order.algorithm_id == binding_id
            and order.broker_id == state.broker_id
            and order.pair_code == state.pair.pair_code
            for order in state.pending_orders
        ):
            return ()
        if any(
            position.broker_id == state.broker_id
            and position.pair_code == state.pair.pair_code
            and position.algorithm_id in (binding_id, "netting")
            for position in state.positions
        ):
            return ()

        candles = state.history[-2:]
        if all(bar.close > bar.open for bar in candles):
            side = 1
        elif all(bar.close < bar.open for bar in candles):
            side = -1
        else:
            return ()

        point_size = Decimal(str(state.parameters.get("point_size", "1")))
        entry_offset = Decimal(str(state.parameters.get("entry_offset", "5")))
        stop_distance = Decimal(str(state.parameters.get("stop_loss_points", "10")))
        target_distance = Decimal(str(state.parameters.get("take_profit_points", "10")))
        volume = Decimal(str(state.parameters.get("volume", "1")))
        expiry = state.parameters.get("expire_after_bars", 3)
        values = (point_size, entry_offset, stop_distance, target_distance, volume)
        if any(not value.is_finite() for value in values):
            raise ValueError("two-candle settings must be finite")
        if min(point_size, stop_distance, target_distance, volume) <= 0 or entry_offset < 0:
            raise ValueError("distances, point_size and volume must be positive; offset >= 0")
        if not isinstance(expiry, int) or isinstance(expiry, bool) or expiry <= 0:
            raise ValueError("expire_after_bars must be a positive integer")
        direction = Decimal(side)
        entry = state.current_bar.close - direction * entry_offset * point_size
        return (
            TradingAction(
                ActionType.OPEN,
                volume=volume,
                side=side,
                limit_price=entry,
                stop_loss=entry - direction * stop_distance * point_size,
                take_profit=entry + direction * target_distance * point_size,
                expires_after_bars=expiry,
            ),
        )
