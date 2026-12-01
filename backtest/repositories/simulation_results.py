"""SQLite persistence for simulation setup and results."""

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from uuid import UUID

from backtest.models.simulation import SimulationResult, SimulationRun


class SimulationResultStore:
    """Durable, dependency-free result store using SQLite."""

    def __init__(self, path: Union[str, Path] = "data/backtest_results.sqlite3") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _initialize(self) -> None:
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS simulation_results (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    context_id TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    generation INTEGER NOT NULL,
                    population INTEGER NOT NULL,
                    fold INTEGER,
                    payoff TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    setup_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    completed_at TEXT NOT NULL,
                    stopped_early INTEGER NOT NULL
                )
                """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS simulation_results_context_generation
                ON simulation_results(context_id, generation, population)
                """)

    def save(self, result: SimulationResult) -> SimulationResult:
        """Persist a result and its reproducible parameter setup."""
        setup = {
            "run": self._run_payload(result.run),
            "context": dict(result.context_snapshot),
        }
        payload = self.serialize_result(result)
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO simulation_results (
                    id, run_id, context_id, label, generation, population, fold,
                    payoff, metrics_json, setup_json, result_json, completed_at,
                    stopped_early
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(result.id),
                    str(result.run.id),
                    str(result.run.context_id),
                    result.run.label,
                    result.run.generation,
                    result.run.population,
                    result.run.fold,
                    str(result.payoff),
                    json.dumps(payload["metrics"], sort_keys=True, default=str),
                    json.dumps(setup, sort_keys=True, default=str),
                    json.dumps(payload, sort_keys=True, default=str),
                    result.completed_at.isoformat(),
                    int(result.stopped_early),
                ),
            )
        return result

    def get(self, result_id: UUID) -> Optional[Dict[str, Any]]:
        """Retrieve one serialized result."""
        with sqlite3.connect(str(self.path)) as connection:
            row = connection.execute(
                "SELECT result_json FROM simulation_results WHERE id = ?",
                (str(result_id),),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def get_by_context(
        self, context_id: UUID, generation: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Retrieve all results for a context, newest first."""
        query = "SELECT result_json FROM simulation_results " "WHERE context_id = ?"
        parameters: List[Any] = [str(context_id)]
        if generation is not None:
            query += " AND generation = ?"
            parameters.append(generation)
        query += " ORDER BY completed_at DESC"
        with sqlite3.connect(str(self.path)) as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [json.loads(row[0]) for row in rows]

    @staticmethod
    def _run_payload(run: SimulationRun) -> Dict[str, Any]:
        return {
            "id": str(run.id),
            "context_id": str(run.context_id),
            "label": run.label,
            "generation": run.generation,
            "population": run.population,
            "fold": run.fold,
            "metadata": dict(run.metadata),
            "bindings": [
                {
                    "id": binding.id,
                    "account_id": str(binding.account_id),
                    "broker_id": str(binding.broker_id),
                    "pair_code": binding.pair_code,
                    "algorithm": "{}.{}".format(
                        binding.algorithm.__class__.__module__,
                        binding.algorithm.__class__.__name__,
                    ),
                    "parameters": binding.parameter_values,
                }
                for binding in run.bindings
            ],
        }

    @classmethod
    def serialize_result(cls, result: SimulationResult) -> Dict[str, Any]:
        """Return the common JSON-ready shape used by storage and reports."""
        return {
            "id": str(result.id),
            "run": cls._run_payload(result.run),
            "context": dict(result.context_snapshot),
            "payoff": str(result.payoff),
            "metrics": dict(result.metrics),
            "balance_history": list(result.balance_history),
            "trades": list(result.trades),
            "order_history": list(result.order_history),
            "position_history": list(result.position_history),
            "completed_at": result.completed_at.isoformat(),
            "stopped_early": result.stopped_early,
        }
