"""Value-at-Risk, Expected Shortfall and out-of-sample backtesting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.stats import chi2, norm

from .distributions import as_losses


@dataclass(frozen=True)
class RiskMetrics:
    var: float
    expected_shortfall: float
    confidence: float

    @property
    def es(self) -> float:
        return self.expected_shortfall

    @property
    def value_at_risk(self) -> float:
        return self.var

    def to_dict(self) -> dict[str, float]:
        return {
            "var": self.var,
            "expected_shortfall": self.expected_shortfall,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class BacktestResult:
    observations: int
    exceptions: int
    exception_rate: float
    expected_rate: float
    kupiec_lr: float
    p_value: float
    passed: bool
    exception_mask: np.ndarray
    confidence: float

    @property
    def breaches(self) -> int:
        return self.exceptions

    def to_dict(self) -> dict[str, Any]:
        return {
            "observations": self.observations,
            "exceptions": self.exceptions,
            "exception_rate": self.exception_rate,
            "expected_rate": self.expected_rate,
            "kupiec_lr": self.kupiec_lr,
            "p_value": self.p_value,
            "passed": self.passed,
            "confidence": self.confidence,
        }


def _confidence(confidence: float) -> float:
    result = float(confidence)
    if not 0.0 < result < 1.0:
        raise ValueError("confidence must be between zero and one")
    return result


def value_at_risk(
    loss_or_pnl: Any,
    confidence: float = 0.99,
    *,
    pnl: bool = False,
    method: str = "linear",
) -> float:
    """Quantile loss VaR, positive for a loss at the selected percentile."""
    losses = as_losses(loss_or_pnl, pnl=pnl)
    if method not in {
        "linear", "interpolated_inverted_cdf", "higher", "lower", "midpoint", "nearest",
    }:
        raise ValueError("unsupported VaR quantile method")
    return float(np.quantile(losses, _confidence(confidence), method=method))


def expected_shortfall(
    loss_or_pnl: Any,
    confidence: float = 0.99,
    *,
    pnl: bool = False,
    method: str = "linear",
) -> float:
    """Average loss beyond VaR (the lower bound is included)."""
    losses = as_losses(loss_or_pnl, pnl=pnl)
    var = value_at_risk(losses, confidence, method=method)
    tail = losses[losses >= var]
    return float(tail.mean() if tail.size else var)


def risk_metrics(
    loss_or_pnl: Any,
    confidence: float = 0.99,
    *,
    pnl: bool = False,
) -> RiskMetrics:
    quantile = _confidence(confidence)
    return RiskMetrics(
        var=value_at_risk(loss_or_pnl, quantile, pnl=pnl),
        expected_shortfall=expected_shortfall(loss_or_pnl, quantile, pnl=pnl),
        confidence=quantile,
    )


def normal_var(mean: float = 0.0, volatility: float = 1.0, confidence: float = 0.99) -> float:
    """Analytical VaR for a normal loss distribution."""
    if volatility < 0 or not np.isfinite(volatility) or not np.isfinite(mean):
        raise ValueError("mean and volatility must be finite with nonnegative volatility")
    return float(mean + float(volatility) * norm.ppf(_confidence(confidence)))


def normal_expected_shortfall(
    mean: float = 0.0, volatility: float = 1.0, confidence: float = 0.99
) -> float:
    """Analytical expected shortfall for a normal loss distribution."""
    alpha = _confidence(confidence)
    if volatility < 0 or not np.isfinite(volatility) or not np.isfinite(mean):
        raise ValueError("mean and volatility must be finite with nonnegative volatility")
    z = norm.ppf(alpha)
    return float(mean + float(volatility) * norm.pdf(z) / (1.0 - alpha))


parametric_var = normal_var


def backtest_var(
    realized_pnl: Any,
    var: float | Any,
    confidence: float = 0.99,
    *,
    significance: float = 0.05,
) -> BacktestResult:
    """Perform the Kupiec unconditional-coverage VaR backtest."""
    pnl = np.asarray(realized_pnl, dtype=float).reshape(-1)
    if pnl.size == 0 or not np.isfinite(pnl).all():
        raise ValueError("realized_pnl must be non-empty and finite")
    limits = np.asarray(var, dtype=float)
    if limits.ndim == 0:
        limits = np.full(pnl.size, float(limits))
    else:
        limits = limits.reshape(-1)
    if limits.size != pnl.size or not np.isfinite(limits).all():
        raise ValueError("var must be scalar or match realized_pnl")
    alpha = _confidence(confidence)
    expected = 1.0 - alpha
    exceptions = -pnl > limits
    breaches = int(exceptions.sum())
    n = int(pnl.size)
    observed = breaches / n
    epsilon = np.finfo(float).tiny
    likelihood = 0.0
    if breaches:
        likelihood += breaches * np.log(observed)
    if breaches < n:
        likelihood += (n - breaches) * np.log(1.0 - observed)
    restricted = breaches * np.log(expected + epsilon) + (n - breaches) * np.log(
        1.0 - expected + epsilon
    )
    lr = max(0.0, 2.0 * (likelihood - restricted))
    p_value = float(chi2.sf(lr, 1))
    level = float(significance)
    if not 0.0 < level < 1.0:
        raise ValueError("significance must be between zero and one")
    return BacktestResult(
        observations=n,
        exceptions=breaches,
        exception_rate=observed,
        expected_rate=expected,
        kupiec_lr=float(lr),
        p_value=p_value,
        passed=bool(p_value >= level),
        exception_mask=exceptions,
        confidence=alpha,
    )


var = value_at_risk
es = expected_shortfall
backtest = backtest_var


__all__ = [
    "BacktestResult",
    "RiskMetrics",
    "backtest",
    "backtest_var",
    "es",
    "expected_shortfall",
    "normal_expected_shortfall",
    "normal_var",
    "parametric_var",
    "risk_metrics",
    "value_at_risk",
    "var",
]
