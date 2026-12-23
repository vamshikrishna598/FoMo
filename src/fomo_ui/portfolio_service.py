"""Persistent portfolio operations for the local pricing desk."""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from inspect import signature
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Mapping
from uuid import uuid4

from derivpricing.portfolio import (
    Book,
    Portfolio,
    PortfolioEngine,
    SQLitePortfolioStore,
    Trade,
    export_json,
    export_trades_csv,
    get_spec,
    import_json,
    import_trades_csv,
)
from fomo_ui.state import DATA_DIR

from .product_registry import ticket_model

DEFAULT_DATABASE = DATA_DIR / "fomo_portfolios.sqlite3"

_TRADE_KEYS = {
    "trade_id",
    "instrument",
    "ticker",
    "quantity",
    "side",
    "multiplier",
    "terms",
    "pricing",
    "entry_price",
    "currency",
    "status",
    "trade_date",
    "portfolio_id",
    "metadata",
    "tickers",
}


def _instrument_term_fields(instrument: str) -> set[str]:
    constructor = get_spec(instrument).instrument_type
    if constructor is None:
        return set()
    if is_dataclass(constructor):
        return {item.name for item in fields(constructor)}
    return set(signature(constructor).parameters)


def product_ticket_to_trade(
    product_id: str,
    payload: Mapping[str, Any] | Any,
    *,
    trade_overrides: Mapping[str, Any] | None = None,
) -> Trade:
    """Convert any registered product ticket into a source ``Trade``."""
    if hasattr(payload, "model_dump"):
        ticket_payload = payload.model_dump(mode="json")
    else:
        ticket_payload = dict(payload)
    ticket = ticket_model(product_id).model_validate(ticket_payload)
    values = ticket.model_dump(mode="json")
    instrument = str(values.get("instrument") or product_id)
    terms_fields = _instrument_term_fields(instrument)
    terms = {key: values[key] for key in terms_fields if key in values}
    excluded = (
        set(terms)
        | {
            "instrument",
            "ticker",
            "tickers",
            "contracts",
            "quantity",
            "position",
            "side",
            "multiplier",
            "entry_premium",
            "entry_price",
            "currency",
            "status",
            "trade_date",
            "trade_id",
            "metadata",
        }
    )
    pricing = {key: value for key, value in values.items() if key not in excluded}
    names = values.get("tickers") or (
        [values["ticker"]] if values.get("ticker") else []
    )
    converted: dict[str, Any] = {
        "instrument": instrument,
        "ticker": values.get("ticker"),
        "tickers": names,
        "quantity": values.get("contracts", values.get("quantity", 1.0)),
        "side": values.get("position", values.get("side", "long")),
        "multiplier": values.get("multiplier"),
        "entry_price": values.get("entry_premium", values.get("entry_price")),
        "currency": values.get("currency", "USD"),
        "terms": terms,
        "pricing": pricing,
        "metadata": {
            "source": "product_ticket",
            "product_id": product_id,
        },
    }
    for key, value in (trade_overrides or {}).items():
        if key not in _TRADE_KEYS:
            raise ValueError(f"Unsupported trade field: {key}")
        if key in {"terms", "pricing", "metadata"} and isinstance(value, Mapping):
            converted[key] = {**converted[key], **dict(value)}
        else:
            converted[key] = value
    converted = {key: value for key, value in converted.items() if value is not None}
    trade = Trade.from_dict(converted)
    # Ensure constructor-level validation happens before a ticket is persisted.
    from derivpricing.portfolio import build_instrument

    build_instrument(trade)
    return trade


class PortfolioService:
    """SQLite-backed operations used by the local FastAPI routes."""

    def __init__(
        self,
        store: SQLitePortfolioStore | str | Path | None = None,
        *,
        market_factory: Callable[[str], Any] | None = None,
    ) -> None:
        if store is None:
            path = DEFAULT_DATABASE
            path.parent.mkdir(parents=True, exist_ok=True)
            self.store = SQLitePortfolioStore(path)
        elif isinstance(store, SQLitePortfolioStore):
            self.store = store
        else:
            path = Path(store)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.store = SQLitePortfolioStore(path)
        self.market_factory = market_factory

    @staticmethod
    def _assign_portfolio(portfolio: Portfolio) -> Portfolio:
        trades = [
            trade
            if trade.portfolio_id == portfolio.portfolio_id
            else replace(trade, portfolio_id=portfolio.portfolio_id)
            for trade in portfolio.trades
        ]
        return replace(portfolio, trades=trades)

    def list_portfolios(self) -> list[Portfolio]:
        return [
            self.store.load_portfolio(portfolio_id)
            for portfolio_id in self.store.list_portfolio_ids()
        ]

    def get_portfolio(self, portfolio_id: str) -> Portfolio:
        return self.store.load_portfolio(str(portfolio_id))

    def create_portfolio(self, payload: Mapping[str, Any] | None = None) -> Portfolio:
        portfolio = Portfolio.from_dict(dict(payload or {}))
        return self.store.save_portfolio(self._assign_portfolio(portfolio))

    def update_portfolio(
        self,
        portfolio_id: str,
        changes: Mapping[str, Any],
    ) -> Portfolio:
        current = self.get_portfolio(portfolio_id)
        values = current.to_dict()
        values.update(dict(changes))
        values["portfolio_id"] = current.portfolio_id
        return self.store.save_portfolio(
            self._assign_portfolio(Portfolio.from_dict(values))
        )

    def delete_portfolio(self, portfolio_id: str) -> None:
        self.get_portfolio(portfolio_id)
        self.store.delete_portfolio(portfolio_id)

    def duplicate_portfolio(
        self,
        portfolio_id: str,
        *,
        name: str | None = None,
    ) -> Portfolio:
        source = self.get_portfolio(portfolio_id)
        duplicate_id = uuid4().hex
        trades = [
            replace(
                trade,
                trade_id=uuid4().hex,
                portfolio_id=duplicate_id,
                metadata={
                    **trade.metadata,
                    "duplicated_from": trade.trade_id,
                },
            )
            for trade in source.trades
        ]
        duplicate = Portfolio(
            portfolio_id=duplicate_id,
            name=name or f"{source.name} (copy)",
            trades=trades,
            currency=source.currency,
            metadata={**source.metadata, "duplicated_from": source.portfolio_id},
        )
        return self.store.save_portfolio(duplicate)

    def close_portfolio(self, portfolio_id: str) -> Portfolio:
        portfolio = self.get_portfolio(portfolio_id)
        portfolio.trades = [
            trade.close() if trade.is_open else trade for trade in portfolio.trades
        ]
        return self.store.save_portfolio(portfolio)

    def list_trades(self, portfolio_id: str) -> list[Trade]:
        return list(self.get_portfolio(portfolio_id).trades)

    def get_trade(self, portfolio_id: str, trade_id: str) -> Trade:
        return self.get_portfolio(portfolio_id).get_trade(trade_id)

    def add_trade(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | Trade,
    ) -> Trade:
        portfolio = self.get_portfolio(portfolio_id)
        trade = payload if isinstance(payload, Trade) else Trade.from_dict(payload)
        trade = portfolio.add_trade(trade)
        self.store.save_portfolio(portfolio)
        return trade

    def update_trade(
        self,
        portfolio_id: str,
        trade_id: str,
        changes: Mapping[str, Any],
    ) -> Trade:
        portfolio = self.get_portfolio(portfolio_id)
        current = portfolio.get_trade(trade_id)
        values = current.to_dict()
        values.update(dict(changes))
        values["trade_id"] = current.trade_id
        values["portfolio_id"] = portfolio.portfolio_id
        updated = Trade.from_dict(values)
        portfolio.replace_trade(trade_id, updated)
        self.store.save_portfolio(portfolio)
        return updated

    def delete_trade(self, portfolio_id: str, trade_id: str) -> None:
        portfolio = self.get_portfolio(portfolio_id)
        portfolio.get_trade(trade_id)
        portfolio.trades = [
            trade for trade in portfolio.trades if trade.trade_id != trade_id
        ]
        self.store.save_portfolio(portfolio)

    def close_trade(
        self,
        portfolio_id: str,
        trade_id: str,
        quantity: float | None = None,
    ) -> Trade:
        portfolio = self.get_portfolio(portfolio_id)
        trade = portfolio.close_trade(trade_id, quantity)
        self.store.save_portfolio(portfolio)
        return trade

    def add_product_ticket(
        self,
        portfolio_id: str,
        product_id: str,
        ticket: Mapping[str, Any] | Any,
        *,
        trade_overrides: Mapping[str, Any] | None = None,
    ) -> Trade:
        trade = product_ticket_to_trade(
            product_id,
            ticket,
            trade_overrides=trade_overrides,
        )
        return self.add_trade(portfolio_id, trade)

    def valuation(self, portfolio_id: str):
        portfolio = self.get_portfolio(portfolio_id)

        def factory(ticker: str) -> Any:
            if self.market_factory is None:
                from derivpricing.marketdata.snapshot import MarketSnapshot

                return MarketSnapshot(ticker)
            value = self.market_factory(ticker)
            return value[0] if isinstance(value, tuple) else value

        engine = PortfolioEngine(market_factory=factory)
        return engine.freeze(portfolio).valuation(portfolio)

    def export_portfolio(self, portfolio_id: str, export_format: str = "json") -> str:
        portfolio = self.get_portfolio(portfolio_id)
        if export_format.lower() == "csv":
            destination = StringIO(newline="")
            export_trades_csv(portfolio, destination)
            return destination.getvalue()
        if export_format.lower() == "json":
            return export_json(portfolio)
        raise ValueError("format must be 'json' or 'csv'")

    def import_desk_trades(self, source: str, name: str) -> Portfolio:
        """Validate the whole USD book before assigning a new local portfolio."""
        import csv

        from derivpricing.portfolio import build_instrument

        if len(source) > 4_000_000:
            raise ValueError("Use a trade CSV under 4 MB.")
        source = source.lstrip("\ufeff")
        required = {"trade_id", "instrument", "ticker", "side", "quantity", "multiplier"}
        ids = set()
        try:
            reader = csv.DictReader(StringIO(source), strict=True)
            fields = reader.fieldnames or []
            if not required <= set(fields) or len(set(fields)) != len(fields):
                raise ValueError("Use the trade template headers without duplicate columns.")
            for i, row in enumerate(reader, 2):
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f"Wrong column count on row {i}.")
                if any(not row[k].strip() for k in required):
                    raise ValueError(f"Missing required value on row {i}.")
                key = row["trade_id"].strip()
                if key in ids:
                    raise ValueError(f"Duplicate trade ID on row {i}.")
                ids.add(key)
                if row.get("currency", "USD").strip().upper() != "USD":
                    raise ValueError(f"Row {i} must use USD.")
                if row.get("portfolio_id", "").strip():
                    raise ValueError("Remove portfolio_id to create a separate portfolio.")
            if not ids:
                raise ValueError("Include at least one trade.")
            trades = import_trades_csv(StringIO(source))
            for trade in trades:
                build_instrument(trade)
        except (csv.Error, KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError(f"Invalid trade file. {exc}") from exc
        book = Portfolio(portfolio_id=uuid4().hex, name=name.strip() or "Uploaded trades",
                         trades=trades)
        return self.store.save_portfolio(self._assign_portfolio(book))

    def import_portfolio(
        self,
        source: str | bytes,
        *,
        import_format: str = "auto",
        name: str | None = None,
    ) -> list[Portfolio]:
        text = source.decode("utf-8") if isinstance(source, bytes) else str(source)
        selected = import_format.lower()
        if selected == "auto":
            selected = "csv" if not text.lstrip().startswith(("{", "[")) else "json"
        if selected == "csv":
            targets: list[Any] = [
                Portfolio(name=name or "Imported portfolio", trades=import_trades_csv(text))
            ]
        elif selected == "json":
            imported = import_json(text)
            if isinstance(imported, Portfolio):
                targets = [imported]
            elif isinstance(imported, Book):
                targets = list(imported.portfolios)
            elif isinstance(imported, Trade):
                targets = [Portfolio(name=name or "Imported portfolio", trades=[imported])]
            else:
                targets = [Portfolio(name=name or "Imported portfolio", trades=imported)]
            if name and len(targets) == 1:
                targets[0] = replace(targets[0], name=name)
        else:
            raise ValueError("format must be 'auto', 'json' or 'csv'")
        return [
            self.store.save_portfolio(self._assign_portfolio(portfolio))
            for portfolio in targets
        ]

