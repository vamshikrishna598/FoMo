"""Immutable P&L run manifests and accounting contract."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite
from types import MappingProxyType
from typing import Any, Mapping
from uuid import uuid4

import pandas as pd

from derivpricing.portfolio import FrozenMarketContext, Portfolio, PortfolioEngine, Trade


def _immutable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _immutable(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(_immutable(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_immutable(item) for item in value)
    return value


class _FrozenDict(dict[Any, Any]):
    """Dictionary-compatible detached input that rejects mutation."""

    def _blocked(self, *_args: Any, **_kwargs: Any) -> None:
        raise TypeError("endpoint input is immutable")

    __setitem__ = _blocked
    __delitem__ = _blocked
    clear = _blocked
    pop = _blocked
    popitem = _blocked
    setdefault = _blocked
    update = _blocked


def _frozen_dict(value: Mapping[str, Any]) -> _FrozenDict:
    return _FrozenDict(
        {
            str(key): _frozen_dict(item)
            if isinstance(item, Mapping)
            else tuple(_immutable(element) for element in item)
            if isinstance(item, (list, tuple))
            else item
            for key, item in value.items()
        }
    )


@dataclass(frozen=True)
class PnLRun:
    """Reproducible, immutable P&L run input and result manifest."""

    opening_snapshot_id: str
    closing_snapshot_id: str
    opening_timestamp: str
    closing_timestamp: str
    timezone: str = "UTC"
    portfolio_id: str | None = None
    position_versions: Mapping[str, int] = field(default_factory=dict)
    trade_ids: tuple[str, ...] = ()
    lot_ids: tuple[str, ...] = ()
    cash_ledger_revision: str = ""
    event_ledger_revision: str = ""
    model_versions: Mapping[str, str] = field(default_factory=dict)
    overrides: Mapping[str, Any] = field(default_factory=dict)
    market_sources: Mapping[str, Any] = field(default_factory=dict)
    settings: Mapping[str, Any] = field(default_factory=dict)
    seed: int = 42
    currency: str = "USD"
    methodology: str = "greek"
    run_id: str = field(default_factory=lambda: uuid4().hex)
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    input_hash: str = ""
    code_version: str = "python"
    demo: bool = False

    def __post_init__(self) -> None:
        if self.opening_snapshot_id == self.closing_snapshot_id:
            raise ValueError("Opening and closing snapshot IDs must differ")
        if str(self.currency).upper() != "USD":
            raise ValueError("Only USD aggregation is currently supported")
        if not isfinite(float(self.seed)):
            raise ValueError("seed must be finite")
        object.__setattr__(self, "currency", str(self.currency).upper())
        for name in (
            "position_versions",
            "model_versions",
            "overrides",
            "market_sources",
            "settings",
        ):
            object.__setattr__(self, name, _immutable(getattr(self, name)))


@dataclass(frozen=True)
class AttributionSettings:
    method: str = "greek"
    greek_mode: str = "extended"
    factor_order: tuple[str, ...] = (
        "time",
        "spot",
        "rate",
        "dividend_yield",
        "vol",
        "correlation",
        "credit",
    )
    surface_convention: str = "sticky_strike"
    materiality: float = 0.01
    shapley_budget: int = 4096
    seed: int = 42
    tolerance: float = 1e-6

    def __post_init__(self) -> None:
        methods = {"greek", "sequential", "shapley"}
        modes = {"delta", "delta_gamma", "first_order", "extended"}
        conventions = {
            "frozen_trade_iv",
            "sticky_strike",
            "sticky_forward",
            "sticky_delta",
        }
        if self.method not in methods:
            raise ValueError(f"method must be one of {sorted(methods)}")
        if self.greek_mode not in modes:
            raise ValueError(f"greek_mode must be one of {sorted(modes)}")
        if self.surface_convention not in conventions:
            raise ValueError(f"Unsupported surface convention: {self.surface_convention}")
        if self.materiality < 0 or self.shapley_budget < 1:
            raise ValueError("materiality must be nonnegative and budget positive")
        object.__setattr__(self, "factor_order", tuple(self.factor_order))


@dataclass(frozen=True)
class PnLEndpoint:
    """Immutable portfolio and market cutoff restored for one P&L endpoint."""

    snapshot_id: str
    timestamp: str
    target: Portfolio | Trade
    engine: PortfolioEngine | FrozenMarketContext
    position_snapshot: tuple[Any, ...] = ()
    market_snapshot_ids: Mapping[str, str] = field(default_factory=dict)
    market_snapshot: Any = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not str(self.snapshot_id).strip():
            raise ValueError("snapshot_id is required")
        if not str(self.timestamp).strip():
            raise ValueError("timestamp is required")
        target = self.target
        if isinstance(target, Portfolio):
            target = Portfolio.from_dict(target.to_dict())
        else:
            target = Trade.from_dict(target.to_dict())
        source_engine = (
            self.engine
            if isinstance(self.engine, PortfolioEngine)
            else PortfolioEngine(self.engine)
        )
        correlations = {}
        source_context = source_engine.context
        source_correlations = dict(
            getattr(source_context, "_correlations", {}) or {}
        )
        correlation_metadata = dict(
            getattr(source_context, "_correlation_metadata", {}) or {}
        )
        for key, value in source_correlations.items():
            correlations[key] = {
                **correlation_metadata.get(key, {}),
                "matrix": value,
                "ticker_order": key,
            }
        engine = PortfolioEngine(
            markets=dict(getattr(source_engine.context, "_markets", {})),
            as_of=source_engine.context.as_of,
            correlations=correlations,
            pricing=dict(source_engine.pricing),
        )
        required_tickers = {
            ticker
            for trade in (target.trades if isinstance(target, Portfolio) else (target,))
            for ticker in engine.context.names_for(trade)
        }
        missing = sorted(required_tickers - set(engine.context.tickers))
        if missing:
            raise ValueError(
                "PnLEndpoint requires restored markets for: " + ", ".join(missing)
            )
        endpoint_cutoff = pd.to_datetime(self.timestamp, utc=True).normalize()
        for ticker in required_tickers:
            market = engine.context.market(ticker)
            mode = getattr(market, "mode", None)
            if mode == "LIVE":
                raise ValueError(
                    "PnLEndpoint cannot use a LIVE market; restore an immutable "
                    f"historical snapshot for {ticker}"
                )
            market_as_of = getattr(market, "as_of", None)
            if mode is not None and market_as_of is not None:
                market_cutoff = pd.to_datetime(market_as_of, utc=True).normalize()
                if market_cutoff != endpoint_cutoff:
                    raise ValueError(
                        f"Restored market {ticker} does not match the endpoint cutoff"
                    )
        position_snapshot = self.position_snapshot
        if not position_snapshot and isinstance(target, Portfolio):
            from .positions import PositionState

            position_snapshot = PositionState.from_portfolio(target)
        target = _immutable_target(target)
        object.__setattr__(self, "snapshot_id", str(self.snapshot_id))
        object.__setattr__(self, "timestamp", str(self.timestamp))
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "engine", engine)
        object.__setattr__(
            self,
            "position_snapshot",
            tuple(_immutable(item) for item in position_snapshot),
        )
        object.__setattr__(
            self, "market_snapshot_ids", _immutable(self.market_snapshot_ids)
        )
        object.__setattr__(
            self, "market_snapshot", _immutable(deepcopy(self.market_snapshot))
        )
        object.__setattr__(self, "metadata", _immutable(self.metadata))

    @classmethod
    def from_restored(
        cls,
        snapshot_id: str,
        timestamp: str,
        target: Portfolio | Trade | Mapping[str, Any],
        restored_market: Any,
        *,
        position_snapshot: tuple[Any, ...] = (),
        market_snapshot_ids: Mapping[str, str] | None = None,
        engine: PortfolioEngine | FrozenMarketContext | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> "PnLEndpoint":
        portfolio = (
            Portfolio.from_dict(target) if isinstance(target, Mapping) else target
        )
        markets = restored_market
        if isinstance(restored_market, Mapping):
            if "markets" in restored_market:
                markets = restored_market["markets"]
            elif "market" in restored_market:
                markets = restored_market["market"]
        valuation_engine = engine or PortfolioEngine.from_args(markets=markets)
        return cls(
            snapshot_id,
            timestamp,
            portfolio,
            valuation_engine,
            position_snapshot=position_snapshot,
            market_snapshot_ids=market_snapshot_ids or {},
            market_snapshot=restored_market,
            metadata=metadata or {},
        )

    @classmethod
    def from_archive(
        cls,
        snapshot_id: str,
        timestamp: str,
        target: Portfolio | Trade | Mapping[str, Any],
        restorer: Any,
        market_snapshot_ids: Mapping[str, str],
        **kwargs: Any,
    ) -> "PnLEndpoint":
        """Restore using a ``restore_snapshot(id)`` compatible interface."""
        restore = getattr(restorer, "restore_snapshot", None)
        if not callable(restore):
            raise TypeError("restorer must expose restore_snapshot(snapshot_id)")
        restored = {
            str(ticker): restore(identifier)
            for ticker, identifier in market_snapshot_ids.items()
        }
        return cls.from_restored(
            snapshot_id,
            timestamp,
            target,
            restored,
            market_snapshot_ids=market_snapshot_ids,
            **kwargs,
        )


@dataclass(frozen=True)
class PnLEndpoints:
    """Immutable pair of restored opening and closing endpoint inputs."""

    opening: PnLEndpoint
    closing: PnLEndpoint

    def __post_init__(self) -> None:
        if not isinstance(self.opening, PnLEndpoint) or not isinstance(
            self.closing, PnLEndpoint
        ):
            raise TypeError("opening and closing must be PnLEndpoint instances")
        if self.opening.snapshot_id == self.closing.snapshot_id:
            raise ValueError("Opening and closing endpoint snapshot IDs must differ")


# Compatibility spelling for callers that prefer the input manifest name.
PnLEndpointInput = PnLEndpoints


def _immutable_target(target: Portfolio | Trade) -> Portfolio | Trade:
    """Detach endpoint holdings from caller-owned mutable collections."""
    def copied_trade(trade: Trade) -> Trade:
        result = Trade.from_dict(trade.to_dict())
        object.__setattr__(result, "terms", _frozen_dict(result.terms))
        object.__setattr__(result, "pricing", _frozen_dict(result.pricing))
        object.__setattr__(result, "metadata", _frozen_dict(result.metadata))
        return result

    if isinstance(target, Trade):
        return copied_trade(target)
    target.trades = tuple(copied_trade(trade) for trade in target.trades)
    target.metadata = _frozen_dict(target.metadata)
    return target
