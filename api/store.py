"""SQLite persistence for local setup drafts."""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
from uuid import uuid4

from api.models.schemas import BacktestSetup


class SetupStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS backtest_setups (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    setup_json TEXT NOT NULL
                )""")

    def save(self, setup: BacktestSetup) -> Dict[str, Any]:
        record = {
            "id": str(uuid4()),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "setup": setup.model_dump(mode="json"),
        }
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute(
                "INSERT INTO backtest_setups (id, created_at, setup_json) VALUES (?, ?, ?)",
                (record["id"], record["created_at"], json.dumps(record["setup"])),
            )
        return record

    def list(self) -> List[Dict[str, Any]]:
        with sqlite3.connect(str(self.path)) as connection:
            rows = connection.execute(
                "SELECT id, created_at, setup_json FROM backtest_setups "
                "ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        return [{"id": row[0], "created_at": row[1], "setup": json.loads(row[2])} for row in rows]
