"""Visualization module for plotting and reporting."""

from backtest.visualization.plots import plot_portfolio_value, plot_drawdown, plot_returns
from backtest.visualization.reports import generate_report, generate_simulation_html_report

__all__ = [
    "plot_portfolio_value",
    "plot_drawdown",
    "plot_returns",
    "generate_report",
    "generate_simulation_html_report",
]
