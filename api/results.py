"""Read-only browsing of existing simulation results."""

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import UUID


class ResultReader:
    def __init__(self, path: Path) -> None:
        self.path = path

    def list(self, limit: int, offset: int) -> Dict[str, Any]:
        if not self.path.exists():
            return {"results": [], "has_more": False}
        with sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True) as connection:
            rows = connection.execute(
                "SELECT id, completed_at, payoff, metrics_json FROM simulation_results "
                "ORDER BY completed_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        results: List[Dict[str, Any]] = [
            {"id": row[0], "completed_at": row[1], "payoff": row[2], "metrics": json.loads(row[3])}
            for row in rows[:limit]
        ]
        return {"results": results, "has_more": len(rows) > limit}

    def get(self, identifier: UUID) -> Optional[Dict[str, Any]]:
        if not self.path.exists():
            return None
        with sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True) as connection:
            row = connection.execute(
                "SELECT result_json FROM simulation_results WHERE id = ?", (str(identifier),)
            ).fetchone()
        return json.loads(row[0]) if row else None
