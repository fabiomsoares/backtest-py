"""Parallel population runner and temporal fold utilities."""

import copy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from backtest.core.simulation_engine import SimulationEngine
from backtest.models.simulation import (
    SimulationContext,
    SimulationResult,
    SimulationRun,
)
from backtest.repositories.simulation_results import SimulationResultStore


def split_context(context: SimulationContext, folds: int, fold: int) -> SimulationContext:
    """Return one held-out temporal fold while preserving chronological order."""
    if folds < 2:
        raise ValueError("folds must be at least 2")
    if fold < 0 or fold >= folds:
        raise ValueError("fold must be in the range 0..folds-1")
    all_timestamps = [
        bar.timestamp for bars in context.market_data.values() for bar in bars
    ]
    if not all_timestamps:
        raise ValueError("simulation context has no market data")
    start_time = min(all_timestamps)
    end_time = max(all_timestamps)
    if start_time == end_time:
        raise ValueError("temporal folds require more than one timestamp")
    duration = end_time - start_time
    fold_start = start_time + duration * fold / folds
    fold_end = start_time + duration * (fold + 1) / folds
    market_data: Dict[Tuple[object, str], List[object]] = {}
    for key, bars in context.market_data.items():
        ordered = sorted(bars, key=lambda bar: bar.timestamp)
        selected = [
            bar
            for bar in ordered
            if fold_start <= bar.timestamp < fold_end
            or (fold == folds - 1 and bar.timestamp == fold_end)
        ]
        if not selected:
            raise ValueError("fold {} has no data for {}".format(fold, key))
        market_data[key] = selected
    return replace(context, market_data=market_data)


class SimulationOptimizer:
    """Evaluate independent runs concurrently and optionally persist them."""

    def __init__(
        self,
        context: SimulationContext,
        store: Optional[SimulationResultStore] = None,
        workers: Optional[int] = None,
    ) -> None:
        self.context = context
        self.store = store
        self.workers = workers

    def run_population(
        self, runs: Sequence[SimulationRun], folds: Optional[int] = None
    ) -> List[SimulationResult]:
        """Run a population, optionally repeating it on temporal folds."""
        jobs: List[Tuple[SimulationContext, SimulationRun]] = []
        for simulation_run in runs:
            if folds is None:
                jobs.append((self.context, copy.deepcopy(simulation_run)))
                continue
            for fold in range(folds):
                folded = split_context(self.context, folds, fold)
                isolated = copy.deepcopy(
                    replace(simulation_run, fold=fold)
                )
                jobs.append((folded, isolated))

        with ThreadPoolExecutor(max_workers=self.workers) as executor:
            results = list(executor.map(self._execute, jobs))
        for result in results:
            if self.store is not None:
                self.store.save(result)
        return results

    @staticmethod
    def _execute(
        job: Tuple[SimulationContext, SimulationRun]
    ) -> SimulationResult:
        context, simulation_run = job
        return SimulationEngine(context).run(simulation_run)

