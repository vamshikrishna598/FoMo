"""Parametric, historical and Monte Carlo portfolio loss distributions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np

from derivpricing.portfolio import FrozenMarketContext, PortfolioEngine

from ._common import RiskTarget, as_engine, target_tickers
from .historical import historical_loss_samples
from .scenarios import MarketScenario, scenario_value


@dataclass(frozen=True)
class LossDistribution:
    losses: np.ndarray
    method: str
    seed: int | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        values = np.asarray(self.losses, dtype=float).reshape(-1)
        if values.size == 0:
            raise ValueError("loss distribution cannot be empty")
        if not np.isfinite(values).all():
            raise ValueError("loss distribution must be finite")
        object.__setattr__(self, "losses", values)

    @property
    def samples(self) -> np.ndarray:
        return self.losses

    @property
    def mean(self) -> float:
        return float(np.mean(self.losses))

    @property
    def std(self) -> float:
        return float(np.std(self.losses, ddof=1)) if self.losses.size > 1 else 0.0

    def __iter__(self):
        return iter(self.losses)

    def __len__(self) -> int:
        return len(self.losses)


def as_losses(pnl_or_losses: Any, *, pnl: bool = False) -> np.ndarray:
    values = np.asarray(
        getattr(pnl_or_losses, "losses", pnl_or_losses), dtype=float
    ).reshape(-1)
    if values.size == 0 or not np.isfinite(values).all():
        raise ValueError("loss samples must be non-empty and finite")
    return -values if pnl else values


def parametric_loss_distribution(
    mean: float = 0.0,
    volatility: float = 1.0,
    *,
    samples: int = 100_000,
    seed: int | None = None,
    distribution: str = "normal",
    df: float = 5.0,
) -> LossDistribution:
    """Draw a loss distribution with specified mean and standard deviation."""
    mean = float(mean)
    volatility = float(volatility)
    if not np.isfinite(mean) or not np.isfinite(volatility) or volatility < 0:
        raise ValueError("mean and volatility must be finite with nonnegative volatility")
    if int(samples) < 1:
        raise ValueError("samples must be positive")
    rng = np.random.default_rng(seed)
    if distribution.lower() == "normal":
        draws = rng.normal(mean, volatility, int(samples))
    elif distribution.lower() in ("student_t", "student-t", "t"):

        if df <= 2:
            raise ValueError("df must exceed two for finite standard deviation")
        draws = mean + volatility * rng.standard_t(float(df), int(samples)) * np.sqrt(
            (float(df) - 2.0) / float(df)
        )
    else:
        raise ValueError("distribution must be 'normal' or 'student_t'")
    return LossDistribution(
        draws,
        "parametric",
        seed=seed,
        metadata={"mean": mean, "volatility": volatility, "distribution": distribution},
    )


def historical_loss_distribution(
    historical_pnl: Any = None,
    *,
    returns: Any | None = None,
    exposures: Any | None = None,
    linear: bool = True,
) -> LossDistribution:
    """Build a loss distribution from P&L or factor-return observations."""
    if historical_pnl is not None and returns is not None:
        raise ValueError("Provide historical_pnl or returns, not both")
    if returns is None:
        if historical_pnl is None:
            raise ValueError("historical_pnl or returns is required")
        losses = as_losses(historical_pnl, pnl=True)
    else:
        losses = historical_loss_samples(returns, exposures, linear=linear)
    return LossDistribution(losses, "historical")


def monte_carlo_loss_distribution(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    *,
    volatilities: float | Mapping[str, float] | Sequence[float],
    means: float | Mapping[str, float] | Sequence[float] = 0.0,
    correlation: Any | None = None,
    horizon_years: float = 1.0 / 252.0,
    samples: int = 10_000,
    seed: int | None = None,
    random_normals: Any | None = None,
) -> LossDistribution:
    """Full-revalue GBM spot scenarios using common random numbers across assets."""
    base_engine = as_engine(engine)
    tickers = target_tickers(target, base_engine)
    if not tickers:
        raise ValueError("Monte Carlo full revaluation requires at least one underlying")
    count = len(tickers)

    def vector(value: Any, label: str) -> np.ndarray:
        if isinstance(value, Mapping):
            missing = [item for item in tickers if item not in value]
            if missing:
                raise ValueError(f"{label} is missing ticker(s): {', '.join(missing)}")
            result = np.asarray([float(value[item]) for item in tickers])
        else:
            result = np.atleast_1d(np.asarray(value, dtype=float))
            if result.size == 1:
                result = np.repeat(result.item(), count)
        if result.size != count or not np.isfinite(result).all():
            raise ValueError(f"{label} must be scalar or match all tickers")
        return result.astype(float)

    sigma = vector(volatilities, "volatilities")
    mu = vector(means, "means")
    if np.any(sigma < 0):
        raise ValueError("volatilities must be nonnegative")
    horizon = float(horizon_years)
    if horizon <= 0 or not np.isfinite(horizon):
        raise ValueError("horizon_years must be positive")
    if int(samples) < 1:
        raise ValueError("samples must be positive")
    if random_normals is None:
        normals = np.random.default_rng(seed).standard_normal((int(samples), count))
    else:
        normals = np.asarray(random_normals, dtype=float)
        if normals.shape != (int(samples), count) or not np.isfinite(normals).all():
            raise ValueError("random_normals must have shape (samples, underlying count)")
    if correlation is None and count == 1:
        matrix = np.eye(1)
        correlation_metadata = {
            "source": "single_asset",
            "ticker_order": tickers,
        }
    elif correlation is None:
        try:
            matrix = base_engine.context.correlation_for(tickers)
            correlation_metadata = dict(
                base_engine.context.correlation_metadata(tickers)
            )
        except ValueError as error:
            raise ValueError(
                "Multi-asset Monte Carlo VaR requires an explicit, historical "
                "or archived correlation with provenance."
            ) from error
    else:
        from derivpricing.instruments.equity.market_adapter import (
            validate_correlation,
        )

        correlation_metadata = dict(correlation) if isinstance(correlation, Mapping) else {}
        ticker_order = correlation_metadata.get(
            "ticker_order", correlation_metadata.get("tickers")
        )
        if ticker_order is not None and tuple(
            str(item).strip().upper() for item in ticker_order
        ) != tickers:
            raise ValueError("Correlation ticker order does not match portfolio order")
        correlation_value = (
            correlation_metadata.get(
                "matrix", correlation_metadata.get("value")
            )
            if correlation_metadata
            else correlation
        )
        matrix = validate_correlation(
            correlation_value,
            expected_size=count,
            reject_near_singular=True,
        )
        correlation_metadata = {
            **correlation_metadata,
            "source": correlation_metadata.get("source", "supplied"),
            "ticker_order": tickers,
        }
    from derivpricing.instruments.equity.market_adapter import validate_correlation

    matrix = validate_correlation(
        matrix, expected_size=count, reject_near_singular=True
    )
    try:
        factor = np.linalg.cholesky(matrix)
    except np.linalg.LinAlgError as error:
        raise ValueError("correlation is too singular for Monte Carlo simulation") from error
    correlated = normals @ factor.T
    shocks = np.exp(
        (mu - 0.5 * sigma**2) * horizon + sigma * np.sqrt(horizon) * correlated
    ) - 1.0
    base = float(base_engine.value(target))
    losses = np.empty(int(samples), dtype=float)
    for index, path_shock in enumerate(shocks):
        scenario = MarketScenario(
            name=f"mc-{index}",
            spot=dict(zip(tickers, path_shock.tolist())),
            relative={"spot": True},
        )
        losses[index] = base - scenario_value(target, base_engine, scenario)
    return LossDistribution(
        losses,
        "monte_carlo",
        seed=seed,
        metadata={
            "tickers": tickers,
            "horizon_years": horizon,
            "correlation": matrix.tolist(),
            "correlation_source": correlation_metadata.get("source"),
            "correlation_metadata": correlation_metadata,
        },
    )


monte_carlo_losses = monte_carlo_loss_distribution
normal_loss_distribution = parametric_loss_distribution


__all__ = [
    "LossDistribution",
    "as_losses",
    "historical_loss_distribution",
    "monte_carlo_loss_distribution",
    "monte_carlo_losses",
    "normal_loss_distribution",
    "parametric_loss_distribution",
]
