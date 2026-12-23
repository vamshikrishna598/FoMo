"""Internal helpers shared by portfolio risk modules."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Iterable, Mapping

from derivpricing.portfolio import FrozenMarketContext, PortfolioEngine
from derivpricing.portfolio.models import Book, Portfolio, Position, Trade

RiskTarget = Portfolio | Book | Position | Trade | Iterable[Trade]


def as_engine(engine: PortfolioEngine | FrozenMarketContext | Any) -> PortfolioEngine:
    """Coerce a valuation input to the public portfolio engine."""
    return PortfolioEngine.from_args(engine)


def target_trades(target: RiskTarget) -> tuple[Trade, ...]:
    """Return the open trades represented by any supported portfolio target."""
    if isinstance(target, Trade):
        return (target,) if target.is_open else ()
    if isinstance(target, Position):
        return tuple(target.trades) if target.trades else (target.valuation_trade(),)
    if isinstance(target, (Portfolio, Book)):
        return tuple(
            trade
            for trade in (target.open_trades if isinstance(target, Portfolio) else target.trades)
            if trade.is_open
        )
    return tuple(trade for trade in target if trade.is_open)


def target_tickers(target: RiskTarget, engine: PortfolioEngine) -> tuple[str, ...]:
    """Return a stable, de-duplicated ticker ordering for a target."""
    result: list[str] = []
    for trade in target_trades(target):
        for ticker in engine.context.names_for(trade):
            if ticker not in result:
                result.append(ticker)
    return tuple(result)


def map_trade(
    target: RiskTarget,
    function,
) -> RiskTarget:
    """Clone a portfolio-shaped target while preserving its public model type."""
    if isinstance(target, Trade):
        return function(target)
    if isinstance(target, Position):
        if target.trades:
            trades = tuple(function(trade) for trade in target.trades)
            representative = trades[0]
            return replace(
                target,
                terms=representative.terms,
                trades=trades,
                unit_value=None,
                market_value=None,
            )
        representative = function(target.valuation_trade())
        return replace(
            target,
            terms=representative.terms,
            unit_value=None,
            market_value=None,
        )
    if isinstance(target, Portfolio):
        return replace(target, trades=[function(trade) for trade in target.trades])
    if isinstance(target, Book):
        portfolios = [
            replace(portfolio, trades=[function(trade) for trade in portfolio.trades])
            for portfolio in target.portfolios
        ]
        return replace(target, portfolios=portfolios)
    return tuple(function(trade) for trade in target)


def named_value(values: Mapping[str, Any] | None, ticker: str, default: Any = 0.0) -> Any:
    """Resolve a scalar or ticker-keyed scenario input."""
    if values is None:
        return default
    if not isinstance(values, Mapping):
        return values
    return values.get(ticker, values.get("*", values.get("ALL", default)))


def finite_value(value: Any, label: str) -> float:
    result = float(value)
    from math import isfinite

    if not isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result
