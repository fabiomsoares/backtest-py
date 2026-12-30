"""Trading strategies module."""

from backtest.strategies.base import BaseStrategy
from backtest.strategies.moving_average import MovingAverageStrategy
from backtest.strategies.momentum import MomentumStrategy
from backtest.strategies.one_bar_momentum import OneBarMomentumAlgorithm
from backtest.strategies.simulation_sma import SimpleMovingAverageAlgorithm
from backtest.strategies.two_candle_limit import TwoCandleLimitAlgorithm
from backtest.strategies.range_position import RangePositionAlgorithm, RangePositionSettings

__all__ = [
    "BaseStrategy",
    "MovingAverageStrategy",
    "MomentumStrategy",
    "OneBarMomentumAlgorithm",
    "SimpleMovingAverageAlgorithm",
    "TwoCandleLimitAlgorithm",
    "RangePositionAlgorithm",
    "RangePositionSettings",
]
