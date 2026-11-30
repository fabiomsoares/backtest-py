"""Trading strategies module."""

from backtest.strategies.base import BaseStrategy
from backtest.strategies.moving_average import MovingAverageStrategy
from backtest.strategies.momentum import MomentumStrategy
from backtest.strategies.simulation_sma import SimpleMovingAverageAlgorithm

__all__ = [
    "BaseStrategy",
    "MovingAverageStrategy",
    "MomentumStrategy",
    "SimpleMovingAverageAlgorithm",
]
