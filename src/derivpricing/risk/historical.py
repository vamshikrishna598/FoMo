"""Historical factor scenarios and historical full-revaluation helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from derivpricing.portfolio import FrozenMarketContext, PortfolioEngine

from ._common import RiskTarget, as_engine, target_tickers


@dataclass(frozen=True)
class HistoricalScenario:
    date: Any
    shocks: Mapping[str, float]
    factor: str = "spot"

    @property
    def name(self) -> str:
        return str(self.date)

    def to_market_scenario(self):
        from .scenarios import MarketScenario

        return MarketScenario(
            name=self.name,
            **{self.factor: dict(self.shocks)},
            relative={self.factor: True},
            metadata={"date": self.date},
        )


def _returns_matrix(
    returns: Any,
    tickers: Sequence[str] | None,
) -> tuple[np.ndarray, tuple[str, ...], tuple[Any, ...]]:
    if hasattr(returns, "to_numpy"):
        matrix = np.asarray(returns.to_numpy(), dtype=float)
        columns = tuple(str(item) for item in getattr(returns, "columns"))
        dates = tuple(getattr(returns, "index"))
    elif isinstance(returns, Mapping):
        columns = tuple(str(item) for item in returns)
        series = [np.asarray(returns[item], dtype=float).reshape(-1) for item in columns]
        if len({len(item) for item in series}) != 1:
            raise ValueError("historical return series must have equal lengths")
        matrix = np.column_stack(series)
        dates = tuple(range(matrix.shape[0]))
    else:
        matrix = np.asarray(returns, dtype=float)
        if matrix.ndim == 1:
            matrix = matrix.reshape(-1, 1)
        columns = tuple(tickers or (f"factor-{i}" for i in range(matrix.shape[1])))
        dates = tuple(range(matrix.shape[0]))
    if tickers is not None and columns != tuple(tickers):
        if matrix.shape[1] != len(tickers):
            raise ValueError("tickers must match historical return columns")
        columns = tuple(str(item) for item in tickers)
    if matrix.ndim != 2 or matrix.shape[0] == 0 or not np.isfinite(matrix).all():
        raise ValueError("historical returns must be a non-empty finite matrix")
    return matrix, columns, dates


def historical_scenarios(
    returns: Any,
    tickers: Sequence[str] | None = None,
    *,
    factor: str = "spot",
    worst: int | None = None,
) -> tuple[HistoricalScenario, ...]:
    """Convert observed factor returns into reusable relative market shocks."""
    matrix, columns, dates = _returns_matrix(returns, tickers)
    scenarios = tuple(
        HistoricalScenario(
            date=dates[index],
            shocks=dict(zip(columns, row.tolist())),
            factor=factor,
        )
        for index, row in enumerate(matrix)
    )
    if worst is not None:
        if worst < 1:
            raise ValueError("worst must be positive")
        scenarios = tuple(
            sorted(scenarios, key=lambda item: sum(item.shocks.values()))[: int(worst)]
        )
    return scenarios


def historical_loss_samples(
    returns: Any,
    exposures: Any | None = None,
    *,
    tickers: Sequence[str] | None = None,
    linear: bool = True,
) -> np.ndarray:
    """Compute historical losses from linear exposures or portfolio P&L."""
    matrix, columns, _ = _returns_matrix(returns, tickers)
    if exposures is None:
        if matrix.shape[1] != 1:
            raise ValueError("exposures are required for multiple factor returns")
        pnl = matrix[:, 0]
    else:
        if isinstance(exposures, Mapping):
            vector = np.asarray([float(exposures.get(name, 0.0)) for name in columns])
        else:
            vector = np.atleast_1d(np.asarray(exposures, dtype=float))
        if vector.size != matrix.shape[1]:
            raise ValueError("exposures must match historical return factors")
        pnl = matrix @ vector
    if not linear:
        raise ValueError("Non-linear historical losses require historical_portfolio_losses")
    return -pnl


def historical_portfolio_losses(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    returns: Any,
    *,
    tickers: Sequence[str] | None = None,
) -> np.ndarray:
    """Full-revalue a portfolio under each observed historical factor vector."""
    base_engine = as_engine(engine)
    names = tuple(tickers) if tickers is not None else target_tickers(target, base_engine)
    scenarios = historical_scenarios(returns, names or None)
    base = float(base_engine.value(target))
    from .scenarios import scenario_value

    return np.asarray(
        [
            base - scenario_value(target, base_engine, scenario.to_market_scenario())
            for scenario in scenarios
        ],
        dtype=float,
    )


build_historical_scenarios = historical_scenarios


__all__ = [
    "HistoricalScenario",
    "build_historical_scenarios",
    "historical_loss_samples",
    "historical_portfolio_losses",
    "historical_scenarios",
]
