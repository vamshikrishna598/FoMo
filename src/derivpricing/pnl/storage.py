"""Append-only immutable P&L run persistence."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .exceptions import validate_exception


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _json_value(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_value(item) for item in value]
    return value


def _manifest(payload: dict[str, Any]) -> str:
    return json.dumps(_json_value(payload), sort_keys=True, allow_nan=False)


class PnLRunStore:
    def __init__(self, database: str | Path = ":memory:") -> None:
        self.database = str(database)
        self._memory = database == ":memory:"
        self._connection = sqlite3.connect(":memory:") if self._memory else None
        self._create()

    def _connect(self) -> sqlite3.Connection:
        if self._memory:
            return self._connection  # type: ignore[return-value]
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        return connection

    def _create(self) -> None:
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS pnl_runs (
                    run_id TEXT PRIMARY KEY,
                    portfolio_id TEXT,
                    demo INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    manifest TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_pnl_runs_created
                    ON pnl_runs(created_at DESC);
                CREATE TABLE IF NOT EXISTS pnl_exceptions (
                    exception_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    trade_id TEXT,
                    status TEXT NOT NULL,
                    reviewer_note TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pnl_review_notes (
                    run_id TEXT NOT NULL,
                    exception_id TEXT NOT NULL,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pnl_run_links (
                    run_id TEXT PRIMARY KEY,
                    parent_run_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pnl_exception_history (
                    history_id TEXT PRIMARY KEY,
                    exception_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    trade_id TEXT,
                    status TEXT NOT NULL,
                    justification TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS pnl_runs_immutable_update
                BEFORE UPDATE ON pnl_runs
                BEGIN
                    SELECT RAISE(ABORT, 'P&L runs are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS pnl_runs_immutable_delete
                BEFORE DELETE ON pnl_runs
                BEGIN
                    SELECT RAISE(ABORT, 'P&L runs are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS pnl_exception_history_immutable_update
                BEFORE UPDATE ON pnl_exception_history
                BEGIN
                    SELECT RAISE(ABORT, 'P&L exception history is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS pnl_exception_history_immutable_delete
                BEFORE DELETE ON pnl_exception_history
                BEGIN
                    SELECT RAISE(ABORT, 'P&L exception history is immutable');
                END;
                """
            )
            connection.commit()
        finally:
            if own:
                connection.close()

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = payload["run"]
        text = _manifest(payload)
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                "INSERT INTO pnl_runs VALUES (?, ?, ?, ?, ?, ?)",
                (
                    run["run_id"],
                    run.get("portfolio_id"),
                    int(bool(run.get("demo"))),
                    run["created_at"],
                    run.get("input_hash", ""),
                    text,
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"P&L run {run['run_id']} already exists") from exc
        finally:
            if own:
                connection.close()
        return json.loads(text)

    def save_rerun(
        self,
        parent_run_id: str,
        payload: dict[str, Any],
        *,
        reason: str,
    ) -> dict[str, Any]:
        """Persist a new run and link it to an existing immutable source run."""
        self.get(str(parent_run_id))
        if not str(reason).strip():
            raise ValueError("rerun reason is required")
        stored_payload = json.loads(_manifest(payload))
        stored_payload["run"]["parent_run_id"] = str(parent_run_id)
        stored_payload["run"]["rerun_reason"] = str(reason)
        run_id = str(stored_payload["run"]["run_id"])
        if run_id == str(parent_run_id):
            raise ValueError("a rerun must have a new run_id")
        run = stored_payload["run"]
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                "INSERT INTO pnl_runs VALUES (?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    run.get("portfolio_id"),
                    int(bool(run.get("demo"))),
                    run["created_at"],
                    run.get("input_hash", ""),
                    _manifest(stored_payload),
                ),
            )
            connection.execute(
                "INSERT INTO pnl_run_links VALUES (?, ?, ?, ?)",
                (
                    run_id,
                    str(parent_run_id),
                    str(reason),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as exc:
            connection.rollback()
            raise ValueError(f"P&L rerun {run_id} already exists") from exc
        except Exception:
            connection.rollback()
            raise
        finally:
            if own:
                connection.close()
        return json.loads(_manifest(stored_payload))

    def rerun_parent(self, run_id: str) -> dict[str, Any] | None:
        connection = self._connect()
        own = connection is not self._connection
        try:
            row = connection.execute(
                "SELECT parent_run_id, reason, created_at FROM pnl_run_links WHERE run_id=?",
                (str(run_id),),
            ).fetchone()
        finally:
            if own:
                connection.close()
        if row is None:
            return None
        values = tuple(row)
        return {
            "run_id": str(run_id),
            "parent_run_id": values[0],
            "reason": values[1],
            "created_at": values[2],
        }

    def get(self, run_id: str) -> dict[str, Any]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            row = connection.execute(
                "SELECT manifest FROM pnl_runs WHERE run_id=?", (str(run_id),)
            ).fetchone()
        finally:
            if own:
                connection.close()
        if row is None:
            raise KeyError(run_id)
        text = row["manifest"] if isinstance(row, sqlite3.Row) else row[0]
        return json.loads(text)

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            rows = connection.execute(
                "SELECT manifest FROM pnl_runs ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        finally:
            if own:
                connection.close()
        return [
            json.loads(row["manifest"] if isinstance(row, sqlite3.Row) else row[0])
            for row in rows
        ]

    def add_exception(
        self,
        exception_id: str,
        run_id: str,
        trade_id: str | None,
        payload: dict[str, Any],
        note: str = "",
        *,
        status: str | None = None,
        justification: str | None = None,
        reviewer: str = "system",
    ) -> dict[str, Any]:
        self.get(str(run_id))
        exception = (
            self.get_exception(exception_id)
            if self._exception_exists(exception_id)
            else None
        )
        if exception is not None and (
            exception["run_id"] != str(run_id)
            or exception.get("trade_id") != trade_id
        ):
            raise ValueError("exception_id is already attached to a different run or trade")
        previous = exception["status"] if exception else None
        state = status or str(payload.get("status", "OPEN"))
        reason = note if justification is None else justification
        validated = validate_exception(state, reason, previous_status=previous)
        history_id = uuid4().hex
        created_at = datetime.now(timezone.utc).isoformat()
        stored = _json_value(payload)
        stored.update(validated)
        stored.setdefault("history", [])
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                "INSERT OR REPLACE INTO pnl_exceptions VALUES (?, ?, ?, ?, ?, ?)",
                (
                    exception_id,
                    run_id,
                    trade_id,
                    validated["status"],
                    validated["justification"],
                    _manifest(stored),
                ),
            )
            connection.execute(
                "INSERT INTO pnl_exception_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    history_id,
                    exception_id,
                    run_id,
                    trade_id,
                    validated["status"],
                    validated["justification"],
                    str(reviewer),
                    _manifest(stored),
                    created_at,
                ),
            )
            connection.commit()
        finally:
            if own:
                connection.close()
        return self.get_exception(exception_id)

    def transition_exception(
        self,
        exception_id: str,
        status: str,
        justification: str,
        *,
        reviewer: str,
    ) -> dict[str, Any]:
        current = self.get_exception(str(exception_id))
        return self.add_exception(
            exception_id,
            current["run_id"],
            current.get("trade_id"),
            current["payload"],
            justification=justification,
            status=status,
            reviewer=reviewer,
        )

    def _exception_exists(self, exception_id: str) -> bool:
        connection = self._connect()
        own = connection is not self._connection
        try:
            return connection.execute(
                "SELECT 1 FROM pnl_exceptions WHERE exception_id=?", (str(exception_id),)
            ).fetchone() is not None
        finally:
            if own:
                connection.close()

    def get_exception(self, exception_id: str) -> dict[str, Any]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            row = connection.execute(
                "SELECT exception_id, run_id, trade_id, status, reviewer_note, payload "
                "FROM pnl_exceptions WHERE exception_id=?",
                (str(exception_id),),
            ).fetchone()
            history = connection.execute(
                "SELECT history_id, status, justification, reviewer, payload, created_at "
                "FROM pnl_exception_history WHERE exception_id=? ORDER BY created_at",
                (str(exception_id),),
            ).fetchall()
        finally:
            if own:
                connection.close()
        if row is None:
            raise KeyError(exception_id)
        values = tuple(row)
        return {
            "exception_id": values[0],
            "run_id": values[1],
            "trade_id": values[2],
            "status": values[3],
            "justification": values[4],
            "payload": json.loads(values[5]),
            "history": [
                {
                    "history_id": item[0],
                    "status": item[1],
                    "justification": item[2],
                    "reviewer": item[3],
                    "payload": json.loads(item[4]),
                    "created_at": item[5],
                }
                for item in history
            ],
        }

    def list_exceptions(self, run_id: str) -> list[dict[str, Any]]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            rows = connection.execute(
                "SELECT exception_id FROM pnl_exceptions WHERE run_id=? ORDER BY exception_id",
                (str(run_id),),
            ).fetchall()
        finally:
            if own:
                connection.close()
        return [self.get_exception(str(row[0])) for row in rows]

    def audit_payload(self, run_id: str) -> dict[str, Any]:
        """Return an immutable snapshot enriched with linked exception history."""
        payload = self.get(str(run_id))
        payload["exceptions"] = self.list_exceptions(str(run_id))
        payload["rerun"] = self.rerun_parent(str(run_id))
        return payload
