"""Frozen-context portfolio valuation."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import isfinite
from typing import Any, Callable, Iterable, Mapping

from .models import Book, Portfolio, Position, Trade
from .registry import value_trade
from .serialization import json_safe


class FrozenMarketContext:
    """Resolve each ticker once and reuse that snapshot for the whole context.

    The context deliberately does not expose refresh. A correlation lookup is
    cached too, preventing multi-asset valuation from causing repeated data
    downloads.
    """

    def __init__(
        self,
        markets: Mapping[str, Any] | Iterable[Any] | None = None,
        *,
        as_of: Any = None,
        market_factory: Callable[..., Any] | None = None,
        correlations: Mapping[Any, Any] | None = None,
    ) -> None:
        self.as_of = as_of
        self._market_factory = market_factory
        self._markets: dict[str, Any] = {}
        self._correlations: dict[tuple[str, ...], Any] = {}
        self._correlation_metadata: dict[tuple[str, ...], dict[str, Any]] = {}
        self._load_calls: dict[str, int] = {}
        if markets is not None:
            if isinstance(markets, Mapping):
                values = list(markets.items())
                for name, market in values:
                    ticker = str(
                        getattr(market, "ticker", name) or name
                    ).strip().upper()
                    self._markets[ticker] = market
            else:
                for market in markets:
                    ticker = str(getattr(market, "ticker", "")).strip().upper()
                    if not ticker:
                        raise ValueError("Every supplied market must expose a ticker")
                    self._markets[ticker] = market
        for key, matrix in (correlations or {}).items():
            names = key if isinstance(key, tuple) else tuple(str(key).replace(",", "|").split("|"))
            ordered = tuple(item.strip().upper() for item in names)
            if isinstance(matrix, Mapping):
                value = matrix.get("matrix", matrix.get("value"))
                self._correlation_metadata[ordered] = dict(matrix)
            else:
                value = matrix
                self._correlation_metadata[ordered] = {
                    "source": "supplied_context",
                    "ticker_order": ordered,
                }
            self._correlations[ordered] = value

    @classmethod
    def from_args(
        cls,
        value: Any = None,
        *,
        markets: Any = None,
        market: Any = None,
        **kwargs: Any,
    ) -> "FrozenMarketContext":
        if isinstance(value, cls):
            return value
        if market is not None and markets is None:
            markets = [market] if not isinstance(market, Mapping) else market
        portfolio_types = (Trade, Portfolio, Position, Book)
        if (
            markets is None
            and value is not None
            and not isinstance(value, portfolio_types)
        ):
            markets = value
        if markets is None:
            return cls(**kwargs)
        return cls(markets=markets, **kwargs)

    @property
    def load_calls(self) -> dict[str, int]:
        return dict(self._load_calls)

    @property
    def tickers(self) -> tuple[str, ...]:
        return tuple(sorted(self._markets))

    def _factory(self, ticker: str) -> Any:
        if self._market_factory is None:
            from derivpricing.marketdata.snapshot import MarketSnapshot

            factory = MarketSnapshot
        else:
            factory = self._market_factory
        self._load_calls[ticker] = self._load_calls.get(ticker, 0) + 1
        if self.as_of is None:
            return factory(ticker)
        from inspect import Parameter, signature

        try:
            parameters = signature(factory).parameters.values()
            accepts_as_of = any(
                parameter.name == "as_of"
                or parameter.kind == Parameter.VAR_KEYWORD
                for parameter in parameters
            )
        except (TypeError, ValueError):
            accepts_as_of = False
        if accepts_as_of:
            return factory(ticker, as_of=self.as_of)
        return factory(ticker)

    def market(self, ticker: str) -> Any:
        name = str(ticker).strip().upper()
        if not name:
            raise ValueError("ticker must be non-empty")
        if name not in self._markets:
            self._markets[name] = self._factory(name)
        return self._markets[name]

    def markets(self, tickers: Iterable[str]) -> dict[str, Any]:
        return {name: self.market(name) for name in self.normalise_tickers(tickers)}

    @staticmethod
    def normalise_tickers(tickers: Iterable[str]) -> tuple[str, ...]:
        names = tuple(str(item).strip().upper() for item in tickers)
        if not names or any(not item for item in names):
            raise ValueError("At least one ticker is required")
        if len(names) != len(set(names)):
            raise ValueError("Ticker symbols must be distinct")
        return names

    def names_for(self, trade: Trade) -> tuple[str, ...]:
        names = trade.tickers
        if not names:
            names = tuple(trade.terms.get("tickers") or ())
        if not names and trade.terms.get("ticker"):
            names = (str(trade.terms["ticker"]),)
        if not names and trade.ticker:
            names = (trade.ticker,)
        return self.normalise_tickers(names) if names else ()

    def correlation_for(
        self,
        tickers: Iterable[str],
        supplied: Any = None,
    ) -> Any:
        names = self.normalise_tickers(tickers)
        if len(names) == 1:
            return [[1.0]]
        from derivpricing.instruments.equity.market_adapter import validate_correlation

        if supplied is not None:
            details = dict(supplied) if isinstance(supplied, Mapping) else {}
            ticker_order = details.get("ticker_order") or details.get("tickers")
            if ticker_order is not None and tuple(
                str(item).strip().upper() for item in ticker_order
            ) != names:
                raise ValueError("Correlation ticker order does not match trade order")
            value = details.get("matrix", details.get("value")) if details else supplied
            matrix = validate_correlation(value, expected_size=len(names))
            self._correlations[names] = matrix
            self._correlation_metadata[names] = {
                **details,
                "source": details.get("source", "manual_override"),
                "ticker_order": names,
            }
            return matrix
        if names not in self._correlations:
            first = self.market(names[0])
            estimator = getattr(first, "estimate_historical_correlation", None)
            if estimator is None:
                raise ValueError(
                    "Supply an explicit correlation for multi-asset trades or "
                    "use markets that can estimate historical correlation"
                )
            others = [self.market(name) for name in names[1:]]
            try:
                self._correlations[names] = estimator(others)
            except ValueError as error:
                raise ValueError(
                    "Correlation is unavailable for this portfolio; supply an "
                    "explicit matrix with provenance."
                ) from error
            observed = getattr(first, "resolved_market_inputs", {}).get(
                "correlation", {}
            )
            self._correlation_metadata[names] = {
                **observed,
                "source": observed.get("source", "historical_market"),
                "ticker_order": names,
            }
        matrix = validate_correlation(
            self._correlations[names], expected_size=len(names)
        )
        return matrix

    def correlation_metadata(
        self, tickers: Iterable[str]
    ) -> Mapping[str, Any]:
        names = self.normalise_tickers(tickers)
        self.correlation_for(names)
        return dict(self._correlation_metadata.get(names, {}))


@dataclass(frozen=True)
class PortfolioValuation:
    """Valuation rows plus a signed, scaled total."""

    total: float
    positions: tuple[Position, ...]
    as_of: Any = None
    currency: str = "USD"
    market_loads: Mapping[str, int] = field(default_factory=dict)

    @property
    def value(self) -> float:
        return self.total

    @property
    def market_value(self) -> float:
        return self.total

    def to_dict(self) -> dict[str, Any]:
        return json_safe(self, "valuation")

    @property
    def rows(self) -> tuple[dict[str, Any], ...]:
        return tuple(position.to_dict() for position in self.positions)


class PortfolioEngine:
    """Notebook entry point for persistent, frozen-context valuation."""

    def __init__(
        self,
        context: FrozenMarketContext | None = None,
        *,
        markets: Any = None,
        market: Any = None,
        as_of: Any = None,
        market_factory: Callable[..., Any] | None = None,
        correlations: Mapping[Any, Any] | None = None,
        pricing: Mapping[str, Any] | None = None,
    ) -> None:
        if context is not None and (markets is not None or market is not None):
            raise ValueError("Use either a frozen context or market inputs, not both")
        source = markets
        if source is None and market is not None:
            source = {str(market.ticker): market}
        self.context = context or FrozenMarketContext(
            source,
            as_of=as_of,
            market_factory=market_factory,
            correlations=correlations,
        )
        self.pricing = dict(pricing or {})

    @classmethod
    def from_args(cls, *args: Any, **kwargs: Any) -> "PortfolioEngine":
        if args and isinstance(args[0], cls):
            if len(args) > 1:
                raise TypeError("PortfolioEngine accepts only one positional engine")
            return args[0]
        if args and isinstance(args[0], FrozenMarketContext):
            if len(args) > 1:
                raise TypeError("PortfolioEngine accepts only one positional context")
            return cls(context=args[0], **kwargs)
        if args:
            kwargs.setdefault("markets", args[0])
            if len(args) > 1:
                raise TypeError("PortfolioEngine accepts one positional market source")
        return cls(**kwargs)

    def freeze(
        self,
        target: Portfolio | Book | Trade | Position | Iterable[Trade],
    ) -> "PortfolioEngine":
        """Eagerly resolve all non-cash market inputs for this engine."""
        trades = self._trades(target)
        from .registry import get_spec

        for trade in trades:
            if get_spec(trade.instrument).market_mode not in ("cash",):
                for ticker in self.context.names_for(trade):
                    self.context.market(ticker)
        return self

    @staticmethod
    def _trades(target: Portfolio | Book | Trade | Position | Iterable[Trade]) -> tuple[Trade, ...]:
        if isinstance(target, Trade):
            return (target,)
        if isinstance(target, Position):
            if target.trades:
                return target.trades
            return (target.valuation_trade(),)
        if isinstance(target, Portfolio):
            return tuple(target.open_trades)
        if isinstance(target, Book):
            return tuple(target.trades)
        return tuple(target)

    def positions(
        self,
        target: Portfolio | Book | Iterable[Trade],
    ) -> tuple[Position, ...]:
        if isinstance(target, Portfolio):
            return tuple(target.positions())
        if isinstance(target, Book):
            return tuple(target.positions())
        trades = tuple(target)
        grouped: dict[tuple[Any, ...], list[Trade]] = {}
        for trade in trades:
            if trade.is_open:
                grouped.setdefault(trade.position_key(), []).append(trade)
        return tuple(
            position
            for items in grouped.values()
            if not (position := Position.from_trades(items)).is_flat
        )

    def value_position(self, position: Position) -> float:
        if position.is_flat:
            return 0.0
        trade = position.valuation_trade()
        unit_value = value_trade(trade, self.context, pricing=self.pricing)
        return unit_value * position.quantity * position.multiplier

    def value_trade(self, trade: Trade) -> float:
        if not trade.is_open:
            return 0.0
        unit_value = value_trade(trade, self.context, pricing=self.pricing)
        return unit_value * trade.signed_quantity * trade.multiplier

    def value(
        self,
        target: Portfolio | Book | Position | Trade | Iterable[Trade],
    ) -> float:
        if isinstance(target, Trade):
            return self.value_trade(target)
        if isinstance(target, Position):
            return self.value_position(target)
        return float(sum(self.value_position(position) for position in self.positions(target)))

    def valuation(
        self,
        target: Portfolio | Book | Position | Trade | Iterable[Trade],
    ) -> PortfolioValuation:
        if isinstance(target, Trade):
            positions = (Position.from_trades((target,)),) if target.is_open else ()
            currency = target.currency
        elif isinstance(target, Position):
            positions = () if target.is_flat else (target,)
            currency = target.currency
        else:
            positions = self.positions(target)
            currency = getattr(target, "currency", "USD")
        valued = []
        for position in positions:
            trade = position.valuation_trade()
            unit_value = value_trade(trade, self.context, pricing=self.pricing)
            valued.append(
                position.with_value(unit_value)
                if not position.is_flat
                else replace(position, unit_value=unit_value, market_value=0.0)
            )
        total = sum(item.market_value or 0.0 for item in valued)
        if not isfinite(total):
            raise ValueError("Portfolio valuation must be finite")
        return PortfolioValuation(
            total=float(total),
            positions=tuple(valued),
            as_of=self.context.as_of,
            currency=currency,
            market_loads=self.context.load_calls,
        )

    def __call__(
        self,
        target: Portfolio | Book | Position | Trade | Iterable[Trade],
    ) -> PortfolioValuation:
        return self.valuation(target)
