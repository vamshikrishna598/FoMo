"""Append-only immutable valuation-control persistence."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from derivpricing.portfolio.serialization import json_safe

from .exceptions import EXCEPTION_STATES


class ValuationControlStore:
    def __init__(self, database: str | Path = ":memory:") -> None:
        self.database = str(database)
        self._memory = self.database == ":memory:"
        self._connection = sqlite3.connect(":memory:") if self._memory else None
        self._create()

    def _connect(self) -> sqlite3.Connection:
        if self._connection is not None:
            self._connection.row_factory = sqlite3.Row
            return self._connection
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        return connection

    def _create(self) -> None:
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS valuation_runs (
                  run_id TEXT PRIMARY KEY,
                  portfolio_id TEXT,
                  created_at TEXT NOT NULL,
                  input_hash TEXT NOT NULL,
                  manifest TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_valuation_runs_created
                  ON valuation_runs(created_at DESC);
                CREATE TABLE IF NOT EXISTS valuation_run_links (
                  run_id TEXT PRIMARY KEY,
                  parent_run_id TEXT NOT NULL,
                  reason TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS valuation_exceptions (
                  exception_id TEXT PRIMARY KEY,
                  run_id TEXT NOT NULL,
                  trade_id TEXT,
                  status TEXT NOT NULL,
                  payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS valuation_exception_history (
                  event_id TEXT PRIMARY KEY,
                  exception_id TEXT NOT NULL,
                  run_id TEXT NOT NULL,
                  status TEXT NOT NULL,
                  reviewer TEXT NOT NULL,
                  justification TEXT NOT NULL,
                  payload TEXT NOT NULL,
                  created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS valuation_runs_no_update
                BEFORE UPDATE ON valuation_runs BEGIN
                  SELECT RAISE(ABORT, 'valuation control runs are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS valuation_runs_no_delete
                BEFORE DELETE ON valuation_runs BEGIN
                  SELECT RAISE(ABORT, 'valuation control runs are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS valuation_exception_history_no_update
                BEFORE UPDATE ON valuation_exception_history BEGIN
                  SELECT RAISE(ABORT, 'valuation exception history is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS valuation_exception_history_no_delete
                BEFORE DELETE ON valuation_exception_history BEGIN
                  SELECT RAISE(ABORT, 'valuation exception history is immutable');
                END;
                """
            )
            connection.commit()
        finally:
            if own:
                connection.close()

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        text = json.dumps(json_safe(payload), sort_keys=True, allow_nan=False)
        run = payload.get("run", payload)
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                "INSERT INTO valuation_runs VALUES (?, ?, ?, ?, ?)",
                (
                    run["run_id"],
                    run.get("portfolio_id"),
                    run["created_at"],
                    run.get("input_hash", ""),
                    text,
                ),
            )
            connection.commit()
        finally:
            if own:
                connection.close()
        return json.loads(text)

    def save_corrected(
        self, parent_run_id: str, payload: dict[str, Any], *, reason: str
    ) -> dict[str, Any]:
        self.get(parent_run_id)
        if not reason.strip():
            raise ValueError("correction reason is required")
        run = payload.get("run", payload)
        if run["run_id"] == parent_run_id:
            raise ValueError("a corrected run requires a new run_id")
        stored = self.save(payload)
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                "INSERT INTO valuation_run_links VALUES (?, ?, ?)",
                (run["run_id"], parent_run_id, reason),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            if own:
                connection.close()
        return stored

    def get(self, run_id: str) -> dict[str, Any]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            row = connection.execute(
                "SELECT manifest FROM valuation_runs WHERE run_id=?", (run_id,)
            ).fetchone()
        finally:
            if own:
                connection.close()
        if row is None:
            raise KeyError(run_id)
        return json.loads(row["manifest"] if isinstance(row, sqlite3.Row) else row[0])

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            rows = connection.execute(
                "SELECT manifest FROM valuation_runs ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        finally:
            if own:
                connection.close()
        return [
            json.loads(row["manifest"] if isinstance(row, sqlite3.Row) else row[0])
            for row in rows
        ]

    def add_exception(self, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.get(run_id)
        exception_id = str(payload.get("exception_id") or uuid4().hex)
        status = str(payload.get("status") or "OPEN").upper()
        self._validate_status(status, payload.get("justification", ""))
        stored = dict(payload, exception_id=exception_id, run_id=run_id, status=status)
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                "INSERT INTO valuation_exceptions VALUES (?, ?, ?, ?, ?)",
                (
                    exception_id,
                    run_id,
                    payload.get("trade_id"),
                    status,
                    json.dumps(json_safe(stored), sort_keys=True, allow_nan=False),
                ),
            )
            self._append_exception_event(
                connection, stored, "system", payload.get("justification", "")
            )
            connection.commit()
        finally:
            if own:
                connection.close()
        return self.get_exception(exception_id)

    def transition_exception(
        self, exception_id: str, status: str, justification: str, *, reviewer: str
    ) -> dict[str, Any]:
        current = self.get_exception(exception_id)
        state = str(status).upper()
        self._validate_status(state, justification)
        updated = dict(current["payload"], status=state)
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                "UPDATE valuation_exceptions SET status=?, payload=? "
                "WHERE exception_id=?",
                (
                    state,
                    json.dumps(json_safe(updated), sort_keys=True, allow_nan=False),
                    exception_id,
                ),
            )
            self._append_exception_event(connection, updated, reviewer, justification)
            connection.commit()
        finally:
            if own:
                connection.close()
        return self.get_exception(exception_id)

    @staticmethod
    def _validate_status(status: str, justification: str) -> None:
        if status not in EXCEPTION_STATES:
            raise ValueError(f"status must be one of {EXCEPTION_STATES}")
        if (
            status in {"RESOLVED", "ACCEPTED_WITH_JUSTIFICATION"}
            and not str(justification).strip()
        ):
            raise ValueError(f"justification is required for {status}")

    @staticmethod
    def _append_exception_event(
        connection: sqlite3.Connection,
        payload: dict[str, Any],
        reviewer: str,
        justification: str,
    ) -> None:
        connection.execute(
            "INSERT INTO valuation_exception_history VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                payload["exception_id"],
                payload["run_id"],
                payload["status"],
                str(reviewer),
                str(justification),
                json.dumps(json_safe(payload), sort_keys=True, allow_nan=False),
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    def get_exception(self, exception_id: str) -> dict[str, Any]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            row = connection.execute(
                "SELECT exception_id, run_id, trade_id, status, payload "
                "FROM valuation_exceptions WHERE exception_id=?",
                (exception_id,),
            ).fetchone()
            history = connection.execute(
                "SELECT event_id, status, reviewer, justification, created_at "
                "FROM valuation_exception_history WHERE exception_id=? "
                "ORDER BY created_at",
                (exception_id,),
            ).fetchall()
        finally:
            if own:
                connection.close()
        if row is None:
            raise KeyError(exception_id)
        return {
            "exception_id": row["exception_id"],
            "run_id": row["run_id"],
            "trade_id": row["trade_id"],
            "status": row["status"],
            "payload": json.loads(row["payload"]),
            "history": [dict(item) for item in history],
        }

    def list_exceptions(self, run_id: str) -> list[dict[str, Any]]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            rows = connection.execute(
                "SELECT exception_id FROM valuation_exceptions "
                "WHERE run_id=? ORDER BY exception_id",
                (run_id,),
            ).fetchall()
        finally:
            if own:
                connection.close()
        return [self.get_exception(str(item[0])) for item in rows]

