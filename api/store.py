"""SQLite persistence for local setup drafts."""

import json
import hashlib
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from api.models.schemas import BacktestSetup, LinearTradingRulesDraft, OptimizationDraft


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
            connection.execute("""CREATE TABLE IF NOT EXISTS backtest_setup_versions (
                    setup_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (setup_id, version)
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
            connection.execute(
                "INSERT INTO backtest_setup_versions VALUES (?, ?, ?, ?, ?)",
                (
                    record["id"],
                    setup.algorithm_version,
                    setup.algorithm_source,
                    hashlib.sha256(setup.algorithm_source.encode("utf-8")).hexdigest(),
                    record["created_at"],
                ),
            )
        return record

    def save_algorithm_source(self, identifier: str, source: str) -> Optional[Dict[str, Any]]:
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT created_at, setup_json FROM backtest_setups WHERE id = ?",
                (identifier,),
            ).fetchone()
            if row is None:
                return None
            setup = json.loads(row[1])
            version = int(setup.get("algorithm_version", 1)) + 1
            now = datetime.now(timezone.utc).isoformat()
            setup["algorithm_source"] = source
            setup["algorithm_version"] = version
            connection.execute(
                "UPDATE backtest_setups SET setup_json = ? WHERE id = ?",
                (json.dumps(setup), identifier),
            )
            connection.execute(
                "INSERT INTO backtest_setup_versions VALUES (?, ?, ?, ?, ?)",
                (
                    identifier,
                    version,
                    source,
                    hashlib.sha256(source.encode("utf-8")).hexdigest(),
                    now,
                ),
            )
        return {
            "id": identifier,
            "version": version,
            "source": source,
            "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        }

    def list(self) -> List[Dict[str, Any]]:
        with sqlite3.connect(str(self.path)) as connection:
            rows = connection.execute(
                "SELECT id, created_at, setup_json FROM backtest_setups "
                "ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        return [{"id": row[0], "created_at": row[1], "setup": json.loads(row[2])} for row in rows]

    def get(self, identifier: str) -> Optional[Dict[str, Any]]:
        with sqlite3.connect(str(self.path)) as connection:
            row = connection.execute(
                "SELECT id, created_at, setup_json FROM backtest_setups WHERE id = ?",
                (identifier,),
            ).fetchone()
        return {"id": row[0], "created_at": row[1], "setup": json.loads(row[2])} if row else None


class OptimizationStore:
    """Persist optimization configurations, not jobs or results."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with sqlite3.connect(str(path)) as connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS optimization_drafts (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    draft_json TEXT NOT NULL
                )""")

    def save(self, draft: OptimizationDraft) -> Dict[str, Any]:
        record = {
            "id": str(uuid4()),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "draft",
            "draft": draft.model_dump(mode="json"),
        }
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute(
                "INSERT INTO optimization_drafts (id, created_at, draft_json) VALUES (?, ?, ?)",
                (record["id"], record["created_at"], json.dumps(record["draft"])),
            )
        return record

    def list(self) -> List[Dict[str, Any]]:
        with sqlite3.connect(str(self.path)) as connection:
            rows = connection.execute(
                "SELECT id, created_at, draft_json FROM optimization_drafts "
                "ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        return [
            {"id": row[0], "created_at": row[1], "status": "draft", "draft": json.loads(row[2])}
            for row in rows
        ]


class TradingRulesStore:
    """Persist editable linear trading rules."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS trading_rules (
                    id TEXT PRIMARY KEY,
                    broker TEXT NOT NULL,
                    trading_pair TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    rules_json TEXT NOT NULL,
                    UNIQUE (broker, trading_pair)
                )""")

    def save(self, rules: LinearTradingRulesDraft) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute(
                """INSERT INTO trading_rules
                   (id, broker, trading_pair, created_at, updated_at, rules_json)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (broker, trading_pair) DO UPDATE SET
                       updated_at = excluded.updated_at, rules_json = excluded.rules_json""",
                (
                    str(uuid4()),
                    rules.broker,
                    rules.trading_pair,
                    now,
                    now,
                    json.dumps(rules.model_dump(mode="json", exclude_none=True)),
                ),
            )
            row = connection.execute(
                "SELECT id, created_at, updated_at, rules_json FROM trading_rules "
                "WHERE broker = ? AND trading_pair = ?",
                (rules.broker, rules.trading_pair),
            ).fetchone()
            if row is None:
                raise RuntimeError("saved trading rules could not be read back")
        return self._record(row)

    def list(self) -> List[Dict[str, Any]]:
        with sqlite3.connect(str(self.path)) as connection:
            rows = connection.execute(
                "SELECT id, created_at, updated_at, rules_json FROM trading_rules "
                "ORDER BY broker, trading_pair"
            ).fetchall()
        return [self._record(row) for row in rows]

    def get(self, broker: str, trading_pair: str) -> Optional[Dict[str, Any]]:
        with sqlite3.connect(str(self.path)) as connection:
            row = connection.execute(
                "SELECT id, created_at, updated_at, rules_json FROM trading_rules "
                "WHERE broker = ? AND trading_pair = ?",
                (broker, trading_pair),
            ).fetchone()
        return self._record(row) if row else None

    @staticmethod
    def _record(row: tuple) -> Dict[str, Any]:
        return {
            "id": row[0],
            "created_at": row[1],
            "updated_at": row[2],
            "rules": json.loads(row[3]),
        }
