"""Persisted background execution for the limited causal workspace runner."""

import json
import hashlib
import logging
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import uuid4

from api.models.schemas import BacktestSetup, LinearTradingRulesDraft, ZoneInfo
from api.run_inputs import load_run_bars, source_file
from api.uploads import UploadStore
from backtest.core.causal_momentum import LinearExecutionRules, run_momentum
from backtest.core.tax_ledger import TaxPolicy
from backtest.models.financial_entities import (
    Account,
    Asset,
    AssetType,
    Broker,
    TaxRegime,
    TraderAgent,
    TradingPair,
)
from backtest.models.simulation import PositionMode

logger = logging.getLogger(__name__)


class RunService:
    def __init__(self, path: Path, uploads: UploadStore) -> None:
        self.path = path.resolve()
        self.uploads = uploads
        self.lock_fd = os.open(str(self.path) + ".runner.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "posix":
                import fcntl

                fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            elif os.name == "nt":
                import msvcrt

                if os.fstat(self.lock_fd).st_size == 0:
                    os.write(self.lock_fd, b"0")
                os.lseek(self.lock_fd, 0, os.SEEK_SET)
                msvcrt.locking(self.lock_fd, msvcrt.LK_NBLCK, 1)
            else:
                raise RuntimeError("Run locking is not supported on this platform")
        except OSError as exc:
            os.close(self.lock_fd)
            raise RuntimeError("Another workspace is using this database") from exc
        except BaseException:
            os.close(self.lock_fd)
            raise
        try:
            with sqlite3.connect(str(self.path)) as connection:
                connection.execute("""CREATE TABLE IF NOT EXISTS workspace_runs (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    status TEXT NOT NULL, setup_json TEXT NOT NULL, rules_json TEXT NOT NULL,
                    result_json TEXT, error TEXT
                )""")
                connection.execute(
                    "UPDATE workspace_runs SET status='interrupted', updated_at=?, error=? "
                    "WHERE status IN ('queued', 'running')",
                    (
                        datetime.now(timezone.utc).isoformat(),
                        "Server restarted before the run completed; start a new run.",
                    ),
                )
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="backtest")
        except BaseException:
            os.close(self.lock_fd)
            raise

    def close(self) -> None:
        try:
            self.executor.shutdown(wait=True)
        finally:
            os.close(self.lock_fd)

    def start(self, setup: BacktestSetup, rules: LinearTradingRulesDraft) -> Dict[str, Any]:
        if setup.algorithm != "one-bar-momentum":
            raise ValueError("Only one-bar momentum is available for causal execution")
        if (
            rules.tax_settlement != "local_period_end"
            or rules.partial_month_settlement != "pending"
            or rules.tax_rounding != "half_up"
            or rules.currency_places is None
        ):
            raise ValueError("Complete the tax timing, partial-month and rounding rules first")
        if setup.end_date == date.max or setup.end_date - setup.start_date >= timedelta(
            days=366 * 50
        ):
            raise ValueError(
                "Backtest period must be at most 18,300 days and end before 9999-12-31"
            )
        identifier = str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM workspace_runs WHERE status IN ('queued', 'running')"
            ).fetchone()[0]
            if count >= 4:
                raise ValueError("The run queue is full")
            connection.execute(
                "INSERT INTO workspace_runs (id, created_at, updated_at, status, setup_json, rules_json) "
                "VALUES (?, ?, ?, 'queued', ?, ?)",
                (identifier, now, now, setup.model_dump_json(), rules.model_dump_json()),
            )
        try:
            self.executor.submit(self._execute, identifier, setup, rules)
        except RuntimeError:
            self._fail(identifier, "Server could not start the run")
            raise
        record = self.get(identifier, include_result=False)
        if record is None:
            raise RuntimeError("saved run could not be read back")
        return record

    def _fail(self, identifier: str, error: str) -> None:
        with sqlite3.connect(str(self.path)) as connection:
            connection.execute(
                "UPDATE workspace_runs SET status='failed', updated_at=?, error=? "
                "WHERE id=? AND status IN ('queued', 'running')",
                (datetime.now(timezone.utc).isoformat(), error[:500], identifier),
            )

    def _execute(
        self, identifier: str, setup: BacktestSetup, rules: LinearTradingRulesDraft
    ) -> None:
        try:
            with sqlite3.connect(str(self.path)) as connection:
                updated = connection.execute(
                    "UPDATE workspace_runs SET status='running', updated_at=? WHERE id=? AND status='queued'",
                    (datetime.now(timezone.utc).isoformat(), identifier),
                ).rowcount
            if not updated:
                return
            with source_file(setup, self.uploads) as path:
                bars, end, digest = load_run_bars(setup, path)
            currency = Asset(rules.currency, rules.currency, AssetType.CURRENCY)
            asset = Asset(setup.trading_pair, setup.trading_pair, AssetType.INDICE)
            broker = Broker(setup.broker, setup.broker)
            account = Account(
                TraderAgent(setup.name),
                currency,
                broker,
                TaxRegime("workspace"),
                initial_balance=setup.initial_balance,
            )
            pair = TradingPair(asset, currency, setup.trading_pair)
            execution_rules = LinearExecutionRules(
                rules.tick_size,
                rules.tick_value,
                rules.margin_per_contract,
                rules.round_trip_fee_per_contract,
                rules.allows_limit_orders,
            )
            if rules.currency_places is None:
                raise ValueError("Currency precision is required")
            policy = TaxPolicy(
                ZoneInfo(setup.timezone),
                rules.daily_withholding_percent / Decimal("100"),
                rules.monthly_tax_percent / Decimal("100"),
                rules.carry_monthly_losses,
                rules.carry_unused_withholding,
                rules.currency_places,
            )
            result = run_momentum(
                bars,
                account,
                pair,
                Decimal(str(setup.parameters["volume"])),
                execution_rules,
                policy,
                end,
                setup.allow_negative_balance,
                setup.algorithm_source,
                setup.working_timeframe_minutes,
                PositionMode(setup.position_mode),
            )
            result["setup"] = setup.model_dump(mode="json")
            result["rules"] = rules.model_dump(mode="json")
            result["source_sha256"] = digest
            result["algorithm_source_sha256"] = hashlib.sha256(
                setup.algorithm_source.encode("utf-8")
            ).hexdigest()
            result["bars"] = len(bars)
            with sqlite3.connect(str(self.path)) as connection:
                updated = connection.execute(
                    "UPDATE workspace_runs SET status='completed', updated_at=?, result_json=? "
                    "WHERE id=? AND status='running'",
                    (
                        datetime.now(timezone.utc).isoformat(),
                        json.dumps(result, default=str),
                        identifier,
                    ),
                ).rowcount
            if not updated:
                logger.warning("Run %s was interrupted before result persistence", identifier)
        except Exception as exc:
            logger.exception("Backtest run %s failed", identifier)
            self._fail(identifier, str(exc) or type(exc).__name__)

    @staticmethod
    def _record(row, include_result=False):
        record = {
            "id": row[0],
            "created_at": row[1],
            "updated_at": row[2],
            "status": row[3],
            "setup": json.loads(row[4]),
            "rules": json.loads(row[5]),
            "error": row[7],
        }
        if include_result:
            record["result"] = json.loads(row[6]) if row[6] else None
        return record

    def get(self, identifier: str, include_result: bool = True) -> Optional[Dict[str, Any]]:
        result_column = "result_json" if include_result else "NULL"
        with sqlite3.connect(str(self.path)) as connection:
            row = connection.execute(
                "SELECT id, created_at, updated_at, status, setup_json, rules_json, "
                + result_column
                + ", error FROM workspace_runs WHERE id=?",
                (identifier,),
            ).fetchone()
        return self._record(row, include_result) if row else None

    def list(self, limit: int, offset: int) -> Dict[str, Any]:
        with sqlite3.connect(str(self.path)) as connection:
            rows = connection.execute(
                "SELECT id, created_at, updated_at, status, setup_json, rules_json, NULL, error "
                "FROM workspace_runs ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        return {"runs": [self._record(row) for row in rows[:limit]], "has_more": len(rows) > limit}
