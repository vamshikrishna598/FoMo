"""SQLite persistence using JSON payloads and stable entity IDs."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import Book, Portfolio, Trade


class SQLitePortfolioStore:
    """Small transactional store; no database-specific model objects leak out."""

    def __init__(self, database: str | Path | sqlite3.Connection) -> None:
        self.database = str(database) if not isinstance(database, sqlite3.Connection) else None
        if isinstance(database, sqlite3.Connection):
            self._connection = database
        elif str(database) == ":memory:":
            self._connection = sqlite3.connect(":memory:")
        else:
            self._connection = None
        self._create_schema()

    def _connect(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection
        if self.database is None:
            raise RuntimeError("SQLite store is not connected")
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        return connection

    def _create_schema(self) -> None:
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS portfolio_entities (
                    kind TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (kind, entity_id)
                );
                CREATE INDEX IF NOT EXISTS ix_portfolio_entities_kind
                    ON portfolio_entities(kind);
                """
            )
            connection.commit()
        finally:
            if own:
                connection.close()

    @staticmethod
    def _payload(value: Trade | Portfolio | Book) -> str:
        return json.dumps(value.to_dict(), sort_keys=True, allow_nan=False)

    def _save(self, kind: str, entity_id: str, value: Trade | Portfolio | Book) -> None:
        connection = self._connect()
        own = connection is not self._connection
        try:
            connection.execute(
                """
                INSERT INTO portfolio_entities(kind, entity_id, payload)
                VALUES (?, ?, ?)
                ON CONFLICT(kind, entity_id)
                DO UPDATE SET payload=excluded.payload
                """,
                (kind, entity_id, self._payload(value)),
            )
            connection.commit()
        finally:
            if own:
                connection.close()

    def _load(self, kind: str, entity_id: str) -> dict[str, Any]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            row = connection.execute(
                "SELECT payload FROM portfolio_entities WHERE kind=? AND entity_id=?",
                (kind, entity_id),
            ).fetchone()
        finally:
            if own:
                connection.close()
        if row is None:
            raise KeyError(entity_id)
        payload = row["payload"] if isinstance(row, sqlite3.Row) else row[0]
        return json.loads(payload)

    def _list_ids(self, kind: str) -> list[str]:
        connection = self._connect()
        own = connection is not self._connection
        try:
            rows = connection.execute(
                "SELECT entity_id FROM portfolio_entities WHERE kind=? ORDER BY entity_id",
                (kind,),
            ).fetchall()
        finally:
            if own:
                connection.close()
        return [str(row["entity_id"] if isinstance(row, sqlite3.Row) else row[0]) for row in rows]

    def _delete(self, kind: str, entity_id: str) -> None:
        connection = self._connect()
        own = connection is not self._connection
        try:
            cursor = connection.execute(
                "DELETE FROM portfolio_entities WHERE kind=? AND entity_id=?",
                (kind, entity_id),
            )
            connection.commit()
        finally:
            if own:
                connection.close()
        if cursor.rowcount == 0:
            raise KeyError(entity_id)

    def save_trade(self, trade: Trade) -> Trade:
        self._save("trade", trade.trade_id, trade)
        return trade

    def load_trade(self, trade_id: str) -> Trade:
        return Trade.from_dict(self._load("trade", trade_id))

    def list_trade_ids(self) -> list[str]:
        return self._list_ids("trade")

    def delete_trade(self, trade_id: str) -> None:
        self._delete("trade", trade_id)

    def save_portfolio(self, portfolio: Portfolio) -> Portfolio:
        self._save("portfolio", portfolio.portfolio_id, portfolio)
        return portfolio

    def load_portfolio(self, portfolio_id: str) -> Portfolio:
        return Portfolio.from_dict(self._load("portfolio", portfolio_id))

    def list_portfolio_ids(self) -> list[str]:
        return self._list_ids("portfolio")

    def delete_portfolio(self, portfolio_id: str) -> None:
        self._delete("portfolio", portfolio_id)

    def save_book(self, book: Book) -> Book:
        self._save("book", book.book_id, book)
        return book

    def load_book(self, book_id: str) -> Book:
        return Book.from_dict(self._load("book", book_id))

    def list_book_ids(self) -> list[str]:
        return self._list_ids("book")

    def delete_book(self, book_id: str) -> None:
        self._delete("book", book_id)

    def save(self, target: Trade | Portfolio | Book) -> Trade | Portfolio | Book:
        if isinstance(target, Trade):
            return self.save_trade(target)
        if isinstance(target, Portfolio):
            return self.save_portfolio(target)
        if isinstance(target, Book):
            return self.save_book(target)
        raise TypeError("Store supports Trade, Portfolio, or Book")

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> "SQLitePortfolioStore":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()


PortfolioStore = SQLitePortfolioStore
SQLiteStore = SQLitePortfolioStore
