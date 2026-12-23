"""Vega, correlation and concentration analytics."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Mapping, Sequence

import numpy as np

from derivpricing.portfolio import FrozenMarketContext, PortfolioEngine

from ._common import RiskTarget, as_engine, target_tickers
from .greeks import portfolio_greeks
from .scenarios import run_scenario


@dataclass(frozen=True)
class ConcentrationMetrics:
    gross_exposure: float
    net_exposure: float
    weights: Mapping[str, float]
    herfindahl: float
    effective_names: float
    largest_exposure: str | None
    largest_weight: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "gross_exposure": self.gross_exposure,
            "net_exposure": self.net_exposure,
            "weights": dict(self.weights),
            "herfindahl": self.herfindahl,
            "effective_names": self.effective_names,
            "largest_exposure": self.largest_exposure,
            "largest_weight": self.largest_weight,
        }


def vega_buckets(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    *,
    step: float = 1e-4,
) -> dict[str, float]:
    """Return full-revaluation vega by underlying."""
    values = portfolio_greeks(
        target, engine, vol_step=step, higher_order=False
    )["vega"]
    if isinstance(values, Mapping):
        return {str(key): float(value) for key, value in values.items()}
    names = target_tickers(target, as_engine(engine))
    return {names[0]: float(values)} if names else {}


def correlation_sensitivity(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    correlation: Any,
    *,
    bump: float = 1e-4,
) -> np.ndarray:
    """Return a matrix of full-revaluation correlation cross-sensitivities."""
    names = tuple(target_tickers(target, as_engine(engine)))
    matrix = np.asarray(correlation, dtype=float)
    from derivpricing.instruments.equity.market_adapter import validate_correlation

    matrix = validate_correlation(
        matrix, expected_size=len(names), reject_near_singular=True
    )
    if not isfinite(float(bump)) or bump <= 0:
        raise ValueError("bump must be finite and positive")
    result = np.zeros_like(matrix)
    base_engine = as_engine(engine)
    for row in range(matrix.shape[0]):
        for column in range(row + 1, matrix.shape[1]):
            up = matrix.copy()
            down = matrix.copy()
            up[row, column] = up[column, row] = matrix[row, column] + bump
            down[row, column] = down[column, row] = matrix[row, column] - bump
            up_value = run_scenario(
                target, base_engine, {
                    "name": "correlation-up",
                    "correlation": up,
                }
            ).shocked_value
            down_value = run_scenario(
                target, base_engine, {
                    "name": "correlation-down",
                    "correlation": down,
                }
            ).shocked_value
            result[row, column] = result[column, row] = (
                up_value - down_value
            ) / (2.0 * bump)
    return result


def concentration(
    exposures: Mapping[str, float] | Sequence[float],
    names: Sequence[str] | None = None,
) -> ConcentrationMetrics:
    """Compute gross/net concentration and HHI for signed risk exposures."""
    if isinstance(exposures, Mapping):
        labels = [str(key) for key in exposures]
        values = np.asarray([float(value) for value in exposures.values()], dtype=float)
    else:
        values = np.asarray(exposures, dtype=float).reshape(-1)
        labels = (
            [str(name) for name in names]
            if names is not None
            else [f"factor-{index}" for index in range(values.size)]
        )
    if len(labels) != values.size:
        raise ValueError("names must match exposures")
    if not np.isfinite(values).all():
        raise ValueError("exposures must be finite")
    gross = float(np.abs(values).sum())
    weights = np.abs(values) / gross if gross > 0 else np.zeros_like(values)
    hhi = float(np.square(weights).sum())
    order = int(np.argmax(weights)) if values.size else None
    largest = labels[order] if order is not None else None
    return ConcentrationMetrics(
        gross_exposure=gross,
        net_exposure=float(values.sum()),
        weights={label: float(weight) for label, weight in zip(labels, weights)},
        herfindahl=hhi,
        effective_names=float(1.0 / hhi) if hhi > 0 else 0.0,
        largest_exposure=largest,
        largest_weight=float(weights[order]) if order is not None else 0.0,
    )


def portfolio_concentration(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
) -> ConcentrationMetrics:
    """Concentration of the market values of the net portfolio positions."""
    valuation = as_engine(engine).valuation(target)
    exposures: dict[str, float] = {}
    for position in valuation.positions:
        label = (
            ",".join(position.tickers)
            if position.tickers
            else str(position.instrument)
        )
        exposures[label] = exposures.get(label, 0.0) + float(
            position.market_value or 0.0
        )
    return concentration(exposures)


concentration_metrics = concentration
correlation_risk = correlation_sensitivity


__all__ = [
    "ConcentrationMetrics",
    "concentration",
    "concentration_metrics",
    "correlation_risk",
    "correlation_sensitivity",
    "portfolio_concentration",
    "vega_buckets",
]
