"""Core module for the backtest framework."""

from backtest.core.engine import BacktestEngine
from backtest.core.optimization import SimulationOptimizer, split_context
from backtest.core.simulation_engine import SimulationEngine

__all__ = [
    "BacktestEngine",
    "SimulationEngine",
    "SimulationOptimizer",
    "split_context",
]
