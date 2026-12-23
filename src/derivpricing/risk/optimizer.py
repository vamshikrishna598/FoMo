"""Scipy hedge construction and risk-neutralization utilities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
from scipy.optimize import Bounds, minimize


@dataclass(frozen=True)
class HedgeOptimizationResult:
    quantities: np.ndarray
    objective: float
    residual: np.ndarray
    success: bool
    message: str
    scipy_result: Any

    @property
    def x(self) -> np.ndarray:
        return self.quantities

    @property
    def weights(self) -> np.ndarray:
        return self.quantities

    def to_dict(self) -> dict[str, Any]:
        return {
            "quantities": self.quantities.tolist(),
            "objective": self.objective,
            "residual": self.residual.tolist(),
            "success": self.success,
            "message": self.message,
        }


def optimize_hedge(
    sensitivities: Any,
    current_exposure: Any,
    *,
    target_exposure: Any = 0.0,
    covariance: Any | None = None,
    transaction_costs: Any | None = None,
    regularization: float = 1e-10,
    bounds: Sequence[tuple[float | None, float | None]] | None = None,
    initial: Any | None = None,
    tolerance: float = 1e-10,
    max_iterations: int = 1_000,
) -> HedgeOptimizationResult:
    """Find hedge quantities matching target risk exposures.

    ``sensitivities`` is risk-factors by hedge-instrument. The optimized
    objective is residual variance (or squared regularized residual) plus
    linear transaction costs. Equality constraints ensure the target exposure
    when the system is feasible.
    """
    matrix = np.asarray(sensitivities, dtype=float)
    if matrix.ndim == 1:
        matrix = matrix.reshape(1, -1)
    if matrix.ndim != 2 or matrix.shape[1] == 0:
        raise ValueError("sensitivities must be a two-dimensional matrix")
    current = np.asarray(current_exposure, dtype=float).reshape(-1)
    target = np.asarray(target_exposure, dtype=float).reshape(-1)
    if target.size == 1:
        target = np.full(matrix.shape[0], float(target.item()))
    if current.size == 1:
        current = np.full(matrix.shape[0], float(current.item()))
    if current.size != matrix.shape[0] or target.size != matrix.shape[0]:
        raise ValueError("exposure vectors must match sensitivity rows")
    if (
        not np.isfinite(matrix).all()
        or not np.isfinite(current).all()
        or not np.isfinite(target).all()
    ):
        raise ValueError("hedge inputs must be finite")

    n_assets = matrix.shape[1]
    if covariance is None:
        objective_matrix = np.eye(matrix.shape[0])
    else:
        objective_matrix = np.asarray(covariance, dtype=float)
        if objective_matrix.shape != (matrix.shape[0], matrix.shape[0]):
            raise ValueError("covariance must be square and match sensitivity rows")
        if np.max(np.abs(objective_matrix - objective_matrix.T)) > 1e-10:
            raise ValueError("covariance must be symmetric")
        if np.linalg.eigvalsh(objective_matrix).min() < -1e-10:
            raise ValueError("covariance must be positive semidefinite")
    costs = np.zeros(n_assets) if transaction_costs is None else np.asarray(
        transaction_costs, dtype=float
    ).reshape(-1)
    if costs.size == 1:
        costs = np.full(n_assets, float(costs.item()))
    if costs.size != n_assets:
        raise ValueError("transaction_costs must match hedge instruments")
    desired = target - current
    x0 = np.zeros(n_assets) if initial is None else np.asarray(initial, dtype=float).reshape(-1)
    if x0.size != n_assets:
        raise ValueError("initial must match hedge instruments")
    scipy_bounds = None
    if bounds is not None:
        if len(bounds) != n_assets:
            raise ValueError("bounds must match hedge instruments")
        scipy_bounds = Bounds(
            [item[0] if item[0] is not None else -np.inf for item in bounds],
            [item[1] if item[1] is not None else np.inf for item in bounds],
        )

    def objective(x: np.ndarray) -> float:
        residual = matrix @ x - desired
        return float(
            0.5 * residual @ objective_matrix @ residual
            + costs @ np.abs(x)
            + 0.5 * float(regularization) * x @ x
        )

    constraints = {
        "type": "eq",
        "fun": lambda x: matrix @ x - desired,
        "jac": lambda _x: matrix,
    }
    result = minimize(
        objective,
        x0,
        method="SLSQP",
        jac="3-point",
        bounds=scipy_bounds,
        constraints=constraints,
        options={"ftol": float(tolerance), "maxiter": int(max_iterations)},
    )
    quantities = np.asarray(result.x, dtype=float)
    residual = current + matrix @ quantities - target
    success = bool(result.success and np.max(np.abs(residual), initial=0.0) <= 1e-6)
    return HedgeOptimizationResult(
        quantities=quantities,
        objective=float(objective(quantities)),
        residual=residual,
        success=success,
        message=str(result.message),
        scipy_result=result,
    )


optimize_hedges = optimize_hedge
hedge_optimizer = optimize_hedge


__all__ = [
    "HedgeOptimizationResult",
    "hedge_optimizer",
    "optimize_hedge",
    "optimize_hedges",
]
