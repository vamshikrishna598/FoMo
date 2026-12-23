"""Position state and lot-accounting helpers for P&L."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import isfinite
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from derivpricing.portfolio import Portfolio, Trade


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True)
class PositionState:
    """One immutable trade/lot state at an accounting cutoff."""

    trade_id: str
    instrument: str
    ticker: str | None
    signed_quantity: float
    multiplier: float
    terms: Mapping[str, Any]
    pricing: Mapping[str, Any]
    lot_id: str | None = None
    version: int = 1
    status: str = "open"
    entry_price: float | None = None
    currency: str = "USD"
    portfolio_id: str | None = None
    tickers: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.trade_id:
            raise ValueError("trade_id is required")
        quantity = float(self.signed_quantity)
        if not isfinite(quantity):
            raise ValueError("signed_quantity must be finite")
        object.__setattr__(self, "signed_quantity", quantity)
        object.__setattr__(self, "multiplier", float(self.multiplier))
        object.__setattr__(self, "terms", _freeze(self.terms))
        object.__setattr__(self, "pricing", _freeze(self.pricing))
        object.__setattr__(self, "metadata", _freeze(self.metadata))
        names = tuple(self.tickers)
        if not names and self.ticker:
            names = (str(self.ticker),)
        object.__setattr__(self, "tickers", names)
        object.__setattr__(self, "currency", str(self.currency).upper())

    @classmethod
    def from_trade(
        cls,
        trade: Trade,
        *,
        lot_id: str | None = None,
        version: int | None = None,
    ) -> "PositionState":
        return cls(
            trade_id=trade.trade_id,
            instrument=trade.instrument,
            ticker=trade.ticker,
            signed_quantity=float(trade.signed_quantity),
            multiplier=float(trade.multiplier),
            terms=dict(trade.terms),
            pricing=dict(trade.pricing),
            lot_id=lot_id,
            version=int(trade.metadata.get("version", 1) if version is None else version),
            status=trade.status,
            entry_price=trade.entry_price,
            currency=trade.currency,
            portfolio_id=trade.portfolio_id,
            tickers=trade.tickers,
            metadata=trade.metadata,
        )

    @classmethod
    def from_portfolio(cls, portfolio: Portfolio) -> tuple["PositionState", ...]:
        return tuple(
            cls.from_trade(
                trade,
                lot_id=str(trade.metadata["lot_id"])
                if trade.metadata.get("lot_id") is not None
                else None,
            )
            for trade in sorted(portfolio.trades, key=lambda item: item.trade_id)
        )

    @property
    def active_quantity(self) -> float:
        if self.status not in {"open", "active", "booked", "confirmed"}:
            return 0.0
        return self.signed_quantity

    def to_trade(self) -> Trade:
        quantity = abs(self.active_quantity) or max(abs(self.signed_quantity), 1e-15)
        side = "short" if self.active_quantity < 0 else "long"
        names = self.tickers
        return Trade(
            trade_id=self.trade_id,
            instrument=self.instrument,
            ticker=None if len(names) != 1 else names[0],
            tickers=() if len(names) == 1 else names,
            quantity=quantity,
            side=side,
            multiplier=self.multiplier,
            terms=dict(self.terms),
            pricing=dict(self.pricing),
            entry_price=self.entry_price,
            currency=self.currency,
            status=self.status,
            portfolio_id=self.portfolio_id,
            metadata=dict(self.metadata),
        )


def position_quantity(trades: Iterable[Trade], trade_id: str) -> float:
    """Return signed quantity, preserving closed lots in the input."""
    values = [trade.signed_quantity for trade in trades if trade.trade_id == trade_id]
    return float(sum(values))


def apply_quantity_event(
    state: PositionState,
    quantity: float,
) -> PositionState:
    result = float(state.signed_quantity) + float(quantity)
    if not isfinite(result):
        raise ValueError("position quantity change must be finite")
    return replace(state, signed_quantity=result, version=state.version + 1)
