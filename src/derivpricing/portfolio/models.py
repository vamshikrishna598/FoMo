"""Notebook-friendly trade, position, portfolio and book models."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import Enum
from math import isfinite
from typing import Any, Iterable, Mapping
from uuid import uuid4

from .serialization import freeze, json_safe


class TradeSide(str, Enum):
    LONG = "long"
    SHORT = "short"


class TradeStatus(str, Enum):
    DRAFT = "draft"
    OPEN = "open"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    SETTLED = "settled"


_ACTIVE_STATUSES = {TradeStatus.OPEN.value, "active", "booked", "confirmed"}
_TERMINAL_STATUSES = {
    TradeStatus.CLOSED.value,
    TradeStatus.CANCELLED.value,
    TradeStatus.SETTLED.value,
}


def _side(value: Any) -> str:
    result = str(getattr(value, "value", value)).strip().lower()
    aliases = {"buy": "long", "sell": "short", "+": "long", "-": "short"}
    result = aliases.get(result, result)
    if result not in (TradeSide.LONG.value, TradeSide.SHORT.value):
        raise ValueError("side must be 'long' or 'short'")
    return result


def _status(value: Any) -> str:
    result = str(getattr(value, "value", value)).strip().lower()
    if result in {"active", "booked", "confirmed"}:
        return TradeStatus.OPEN.value
    if result not in {item.value for item in TradeStatus}:
        raise ValueError(f"Unknown trade status: {result}")
    return result


def _names(ticker: Any, tickers: Any) -> tuple[str, ...]:
    names = list(tickers or ())
    if isinstance(tickers, str):
        names = [tickers]
    if ticker:
        single = str(ticker).strip().upper()
        if names and [str(item).strip().upper() for item in names] != [single]:
            raise ValueError("ticker and tickers describe different underlyings")
        names = [single]
    result = tuple(str(item).strip().upper() for item in names if str(item).strip())
    if len(set(result)) != len(result):
        raise ValueError("Underlying tickers must be distinct")
    return result


@dataclass(frozen=True)
class Trade:
    """One standardized trade ticket.

    Quantity is an unsigned contract/count amount; ``side`` supplies the sign.
    Instrument terms and market/pricing choices are separate so an offsetting
    position can be identified independently of valuation settings.
    """

    trade_id: str = field(default_factory=lambda: uuid4().hex)
    instrument: str = ""
    ticker: str | None = None
    quantity: float = 1.0
    side: str = TradeSide.LONG.value
    multiplier: float | None = None
    terms: Mapping[str, Any] = field(default_factory=dict)
    pricing: Mapping[str, Any] = field(default_factory=dict)
    entry_price: float | None = None
    currency: str = "USD"
    status: str = TradeStatus.OPEN.value
    trade_date: date | datetime | str | None = None
    portfolio_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    tickers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        raw_instrument = str(self.instrument or "").strip().lower().replace("-", "_")
        if not raw_instrument:
            raise ValueError("instrument is required")
        from .registry import normalize_instrument

        instrument = normalize_instrument(raw_instrument)
        if not self.trade_id:
            object.__setattr__(self, "trade_id", uuid4().hex)
        quantity = float(self.quantity)
        if not isfinite(quantity) or quantity == 0:
            raise ValueError("quantity must be finite and nonzero")
        side = _side(self.side)
        if quantity < 0:
            quantity = -quantity
            side = TradeSide.SHORT.value if side == TradeSide.LONG.value else TradeSide.LONG.value
        multiplier = self.multiplier
        if multiplier is None:
            from .registry import default_multiplier

            multiplier = float(default_multiplier(instrument))
        multiplier = float(multiplier)
        if not isfinite(multiplier) or multiplier <= 0:
            raise ValueError("multiplier must be finite and positive")
        if self.entry_price is not None and not isfinite(float(self.entry_price)):
            raise ValueError("entry_price must be finite")
        names = _names(self.ticker, self.tickers)
        if not names and "ticker" in self.terms:
            names = _names(self.terms["ticker"], self.terms.get("tickers"))
        object.__setattr__(self, "instrument", instrument)
        object.__setattr__(self, "quantity", quantity)
        object.__setattr__(self, "side", side)
        object.__setattr__(self, "multiplier", multiplier)
        object.__setattr__(self, "status", _status(self.status))
        object.__setattr__(self, "ticker", names[0] if len(names) == 1 else None)
        object.__setattr__(self, "tickers", names)
        terms = dict(json_safe(self.terms, "terms"))
        if raw_instrument == "european_call" and "option_type" not in terms:
            terms["option_type"] = "call"
        elif raw_instrument == "european_put" and "option_type" not in terms:
            terms["option_type"] = "put"
        object.__setattr__(self, "terms", terms)
        object.__setattr__(self, "pricing", dict(json_safe(self.pricing, "pricing")))
        object.__setattr__(self, "metadata", dict(json_safe(self.metadata, "metadata")))
        object.__setattr__(self, "currency", str(self.currency or "USD").strip().upper())

    @property
    def id(self) -> str:
        return self.trade_id

    @property
    def instrument_type(self) -> str:
        return self.instrument

    @property
    def signed_quantity(self) -> float:
        return self.quantity if self.side == TradeSide.LONG.value else -self.quantity

    @property
    def contracts(self) -> float:
        return self.quantity

    @property
    def is_open(self) -> bool:
        return self.status in _ACTIVE_STATUSES

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL_STATUSES

    def position_key(self) -> tuple[Any, ...]:
        return (
            self.instrument,
            self.tickers,
            freeze(self.terms),
            self.multiplier,
            self.currency,
        )

    def book(self) -> "Trade":
        if self.status != TradeStatus.DRAFT.value:
            raise ValueError(f"Cannot book a {self.status} trade")
        return replace(self, status=TradeStatus.OPEN.value)

    def close(self, quantity: float | None = None) -> "Trade":
        if not self.is_open:
            raise ValueError(f"Cannot close a {self.status} trade")
        if quantity is None or abs(float(quantity) - self.quantity) <= 1e-12:
            return replace(self, status=TradeStatus.CLOSED.value)
        amount = float(quantity)
        if amount <= 0 or amount >= self.quantity:
            raise ValueError("Partial close quantity must be between zero and trade quantity")
        return replace(self, quantity=self.quantity - amount)

    def cancel(self) -> "Trade":
        if self.is_terminal:
            raise ValueError(f"Cannot cancel a {self.status} trade")
        return replace(self, status=TradeStatus.CANCELLED.value)

    def settle(self) -> "Trade":
        if not self.is_open:
            raise ValueError(f"Cannot settle a {self.status} trade")
        return replace(self, status=TradeStatus.SETTLED.value)

    def amend(self, **changes: Any) -> "Trade":
        if self.is_terminal:
            raise ValueError(f"Cannot amend a {self.status} trade")
        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        return json_safe(self, "trade")

    def to_json(self, **kwargs: Any) -> str:
        from .io import trade_to_json

        return trade_to_json(self, **kwargs)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Trade":
        values = dict(payload)
        aliases = {
            "id": "trade_id",
            "type": "instrument",
            "product": "instrument",
            "instrument_type": "instrument",
            "symbol": "ticker",
            "position": "side",
            "contracts": "quantity",
        }
        for old, new in aliases.items():
            if old in values and new not in values:
                values[new] = values.pop(old)
        known = cls.__dataclass_fields__
        ticket_values = {key: value for key, value in values.items() if key in known}
        terms = dict(ticket_values.get("terms") or {})
        pricing = dict(ticket_values.get("pricing") or {})
        pricing_fields = {
            "engine",
            "vol_model",
            "vol",
            "vols",
            "paths",
            "seed",
            "steps",
            "steps_per_day",
            "space_steps",
            "time_steps",
            "bridge",
            "width",
            "spread",
            "correlation",
            "spot",
            "rate",
            "dividend_yield",
        }
        for key, value in values.items():
            if key in known or key in {"id", "type", "product", "symbol"}:
                continue
            target = pricing if key in pricing_fields else terms
            target[key] = value
        ticket_values["terms"] = terms
        ticket_values["pricing"] = pricing
        return cls(**ticket_values)

    @classmethod
    def from_json(cls, source: Any) -> "Trade":
        from .io import trade_from_json

        return trade_from_json(source)


@dataclass(frozen=True)
class Position:
    """Net exposure for economically identical, open trades."""

    position_id: str
    instrument: str
    tickers: tuple[str, ...]
    terms: Mapping[str, Any]
    quantity: float
    multiplier: float
    currency: str = "USD"
    trades: tuple[Trade, ...] = ()
    unit_value: float | None = None
    market_value: float | None = None
    portfolio_id: str | None = None

    @property
    def id(self) -> str:
        return self.position_id

    @property
    def net_quantity(self) -> float:
        return self.quantity

    @property
    def signed_quantity(self) -> float:
        return self.quantity

    @property
    def side(self) -> str:
        if self.quantity > 0:
            return TradeSide.LONG.value
        if self.quantity < 0:
            return TradeSide.SHORT.value
        return "flat"

    @property
    def is_flat(self) -> bool:
        return abs(self.quantity) <= 1e-12

    @classmethod
    def from_trades(cls, trades: Iterable[Trade]) -> "Position":
        items = tuple(trades)
        if not items:
            raise ValueError("At least one trade is required")
        keys = {trade.position_key() for trade in items}
        if len(keys) != 1:
            raise ValueError("Position trades must have the same economic contract")
        return cls._from_grouped_trades(items)

    @classmethod
    def _from_grouped_trades(cls, items: Iterable[Trade]) -> "Position":
        """Build a position after an owner has already grouped by position key."""
        items = tuple(items)
        first = items[0]
        portfolio_ids = {trade.portfolio_id for trade in items}
        portfolio_id = next(iter(portfolio_ids)) if len(portfolio_ids) == 1 else None
        return cls(
            position_id=uuid4().hex,
            instrument=first.instrument,
            tickers=first.tickers,
            terms=dict(first.terms),
            quantity=sum(trade.signed_quantity for trade in items),
            multiplier=float(first.multiplier),
            currency=first.currency,
            trades=items,
            portfolio_id=portfolio_id,
        )

    @property
    def ticker(self) -> str | None:
        return self.tickers[0] if len(self.tickers) == 1 else None

    def with_value(self, unit_value: float) -> "Position":
        if not isfinite(float(unit_value)):
            raise ValueError("unit_value must be finite")
        value = float(unit_value) * self.quantity * self.multiplier
        return replace(self, unit_value=float(unit_value), market_value=float(value))

    def valuation_trade(self) -> Trade:
        """Build a representative trade; pricing excludes sign and scale."""
        trade = self.trades[0] if self.trades else None
        pricing = trade.pricing if trade is not None else {}
        return Trade(
            trade_id=self.position_id,
            instrument=self.instrument,
            tickers=self.tickers,
            ticker=None,
            quantity=max(abs(self.quantity), 1e-15),
            side=self.side if not self.is_flat else TradeSide.LONG.value,
            multiplier=1.0,
            terms=self.terms,
            pricing=pricing,
            currency=self.currency,
            portfolio_id=self.portfolio_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return json_safe(self, "position")


@dataclass
class Portfolio:
    """Collection of trades with lifecycle and net-position helpers."""

    portfolio_id: str = field(default_factory=lambda: uuid4().hex)
    name: str = ""
    trades: list[Trade] = field(default_factory=list)
    currency: str = "USD"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.portfolio_id:
            self.portfolio_id = uuid4().hex
        self.name = str(self.name or self.portfolio_id)
        self.currency = str(self.currency or "USD").upper()
        self.trades = [
            item if isinstance(item, Trade) else Trade.from_dict(item)
            for item in self.trades
        ]
        self.metadata = dict(json_safe(self.metadata, "metadata"))
        self._check_unique()

    @property
    def id(self) -> str:
        return self.portfolio_id

    def _check_unique(self) -> None:
        names = [trade.trade_id for trade in self.trades]
        if len(names) != len(set(names)):
            raise ValueError("Trade IDs must be unique within a portfolio")

    def add_trade(self, trade: Trade, *, assign_portfolio: bool = True) -> Trade:
        if not isinstance(trade, Trade):
            trade = Trade.from_dict(trade)
        if any(item.trade_id == trade.trade_id for item in self.trades):
            raise ValueError(f"Trade already exists: {trade.trade_id}")
        if assign_portfolio and trade.portfolio_id != self.portfolio_id:
            trade = replace(trade, portfolio_id=self.portfolio_id)
        self.trades.append(trade)
        return trade

    def add(self, trade: Trade, **kwargs: Any) -> Trade:
        return self.add_trade(trade, **kwargs)

    def get_trade(self, trade_id: str) -> Trade:
        for trade in self.trades:
            if trade.trade_id == trade_id:
                return trade
        raise KeyError(trade_id)

    def amend_trade(self, trade_id: str, **changes: Any) -> Trade:
        trade = self.get_trade(trade_id).amend(**changes)
        self.trades = [trade if item.trade_id == trade_id else item for item in self.trades]
        return trade

    def replace_trade(self, trade_id: str, trade: Trade) -> Trade:
        self.get_trade(trade_id)
        self.trades = [trade if item.trade_id == trade_id else item for item in self.trades]
        self._check_unique()
        return trade

    def close_trade(self, trade_id: str, quantity: float | None = None) -> Trade:
        trade = self.get_trade(trade_id).close(quantity)
        self.trades = [trade if item.trade_id == trade_id else item for item in self.trades]
        return trade

    def cancel_trade(self, trade_id: str) -> Trade:
        trade = self.get_trade(trade_id).cancel()
        self.trades = [trade if item.trade_id == trade_id else item for item in self.trades]
        return trade

    def book_trade(self, trade_id: str) -> Trade:
        trade = self.get_trade(trade_id).book()
        self.trades = [trade if item.trade_id == trade_id else item for item in self.trades]
        return trade

    def positions(self, *, include_flat: bool = False) -> list[Position]:
        grouped: dict[tuple[Any, ...], list[Trade]] = {}
        for trade in self.trades:
            if trade.is_open:
                grouped.setdefault(trade.position_key(), []).append(trade)
        positions = [Position._from_grouped_trades(items) for items in grouped.values()]
        return [position for position in positions if include_flat or not position.is_flat]

    @property
    def open_trades(self) -> list[Trade]:
        return [trade for trade in self.trades if trade.is_open]

    def position_map(self, *, include_flat: bool = False) -> dict[tuple[Any, ...], Position]:
        return {
            position.trades[0].position_key(): position
            for position in self.positions(include_flat=include_flat)
        }

    def value(self, *args: Any, **kwargs: Any) -> float:
        from .valuation import PortfolioEngine

        return PortfolioEngine.from_args(*args, **kwargs).value(self)

    def valuation(self, *args: Any, **kwargs: Any):
        from .valuation import PortfolioEngine

        return PortfolioEngine.from_args(*args, **kwargs).valuation(self)

    def to_dict(self) -> dict[str, Any]:
        return json_safe(self, "portfolio")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Portfolio":
        values = dict(payload)
        if "id" in values and "portfolio_id" not in values:
            values["portfolio_id"] = values.pop("id")
        values["trades"] = [
            item if isinstance(item, Trade) else Trade.from_dict(item)
            for item in values.get("trades", [])
        ]
        known = cls.__dataclass_fields__
        return cls(**{key: value for key, value in values.items() if key in known})

    def to_json(self, **kwargs: Any) -> str:
        from .io import portfolio_to_json

        return portfolio_to_json(self, **kwargs)

    @classmethod
    def from_json(cls, source: Any) -> "Portfolio":
        from .io import portfolio_from_json

        return portfolio_from_json(source)

    def to_csv(self, destination: Any) -> None:
        from .io import export_trades_csv

        export_trades_csv(self.trades, destination)

    @classmethod
    def from_csv(cls, source: Any, **kwargs: Any) -> "Portfolio":
        from .io import import_portfolio_csv

        return import_portfolio_csv(source, **kwargs)


@dataclass
class Book:
    """A named set of portfolios."""

    book_id: str = field(default_factory=lambda: uuid4().hex)
    name: str = ""
    portfolios: list[Portfolio] = field(default_factory=list)
    currency: str = "USD"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.book_id:
            self.book_id = uuid4().hex
        self.name = str(self.name or self.book_id)
        self.currency = str(self.currency or "USD").upper()
        self.portfolios = [
            item if isinstance(item, Portfolio) else Portfolio.from_dict(item)
            for item in self.portfolios
        ]
        self.metadata = dict(json_safe(self.metadata, "metadata"))
        ids = [portfolio.portfolio_id for portfolio in self.portfolios]
        if len(ids) != len(set(ids)):
            raise ValueError("Portfolio IDs must be unique within a book")

    @property
    def id(self) -> str:
        return self.book_id

    @property
    def trades(self) -> list[Trade]:
        return [trade for portfolio in self.portfolios for trade in portfolio.trades]

    def add_portfolio(self, portfolio: Portfolio) -> Portfolio:
        if any(item.portfolio_id == portfolio.portfolio_id for item in self.portfolios):
            raise ValueError(f"Portfolio already exists: {portfolio.portfolio_id}")
        self.portfolios.append(portfolio)
        return portfolio

    def get_portfolio(self, portfolio_id: str) -> Portfolio:
        for portfolio in self.portfolios:
            if portfolio.portfolio_id == portfolio_id:
                return portfolio
        raise KeyError(portfolio_id)

    def positions(self, *, include_flat: bool = False) -> list[Position]:
        grouped: dict[tuple[Any, ...], list[Trade]] = {}
        for portfolio in self.portfolios:
            for trade in portfolio.open_trades:
                key = trade.position_key()
                grouped.setdefault(key, []).append(trade)
        positions = [Position._from_grouped_trades(items) for items in grouped.values()]
        return [position for position in positions if include_flat or not position.is_flat]

    def to_json(self, **kwargs: Any) -> str:
        from .io import book_to_json

        return book_to_json(self, **kwargs)

    @classmethod
    def from_json(cls, source: Any) -> "Book":
        from .io import book_from_json

        return book_from_json(source)

    def value(self, *args: Any, **kwargs: Any) -> float:
        from .valuation import PortfolioEngine

        return PortfolioEngine.from_args(*args, **kwargs).value(self)

    def valuation(self, *args: Any, **kwargs: Any):
        from .valuation import PortfolioEngine

        return PortfolioEngine.from_args(*args, **kwargs).valuation(self)

    def to_dict(self) -> dict[str, Any]:
        return json_safe(self, "book")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Book":
        values = dict(payload)
        if "id" in values and "book_id" not in values:
            values["book_id"] = values.pop("id")
        values["portfolios"] = [
            item if isinstance(item, Portfolio) else Portfolio.from_dict(item)
            for item in values.get("portfolios", [])
        ]
        known = cls.__dataclass_fields__
        return cls(**{key: value for key, value in values.items() if key in known})
