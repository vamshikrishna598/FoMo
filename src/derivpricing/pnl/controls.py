"""Independent P&L controls built only from persisted run fields."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from math import isfinite
from typing import Any


def _number(payload: Mapping[str, Any], key: str) -> float:
    if key not in payload or payload[key] is None:
        raise KeyError(key)
    value = float(payload[key])
    if not isfinite(value):
        raise ValueError(f"{key} must be finite")
    return value


def _result(control: str, expected: float, observed: float, tolerance: float) -> dict[str, Any]:
    if not isfinite(float(tolerance)) or float(tolerance) < 0:
        raise ValueError("tolerance must be finite and nonnegative")
    residual = observed - expected
    return {
        "control": control,
        "expected": expected,
        "observed": observed,
        "residual": residual,
        "net_residual": residual,
        "gross_residual": abs(residual),
        "tolerance": float(tolerance),
        "status": "PASS" if abs(residual) <= tolerance else "FAIL",
    }


def _unavailable(control: str, reason: str, tolerance: float) -> dict[str, Any]:
    return {
        "control": control,
        "expected": None,
        "observed": None,
        "residual": None,
        "net_residual": None,
        "gross_residual": None,
        "tolerance": float(tolerance),
        "status": "UNAVAILABLE",
        "reason": reason,
    }


def position_control(payload: Mapping[str, Any], *, tolerance: float = 0.01) -> dict[str, Any]:
    """Reconcile the independently supplied endpoint, opening and cash fields."""
    try:
        expected = (
            _number(payload, "closing_value")
            - _number(payload, "opening_value")
            + _number(payload, "cash_flows")
        )
        observed = _number(payload, "economic_pnl")
    except KeyError as exc:
        return _unavailable("position", f"missing {exc.args[0]}", tolerance)
    return _result("position", expected, observed, tolerance)


def economic_control(payload: Mapping[str, Any], *, tolerance: float = 0.01) -> dict[str, Any]:
    """Reconcile economic P&L to attribution explanation, without repricing."""
    try:
        expected = _number(payload, "economic_pnl")
        observed = _number(payload, "explained_pnl")
    except KeyError as exc:
        return _unavailable("economic", f"missing {exc.args[0]}", tolerance)
    return _result("economic", expected, observed, tolerance)


def desk_control(payload: Mapping[str, Any], *, tolerance: float = 0.01) -> dict[str, Any]:
    """Compare the independent desk measure; absence is explicitly unavailable."""
    if not isfinite(float(tolerance)) or float(tolerance) < 0:
        raise ValueError("tolerance must be finite and nonnegative")
    if payload.get("desk_pnl") is None:
        return _unavailable("desk", "desk_pnl is not available", tolerance)
    try:
        expected = _number(payload, "economic_pnl")
        observed = _number(payload, "desk_pnl")
    except KeyError as exc:
        return _unavailable("desk", f"missing {exc.args[0]}", tolerance)
    return _result("desk", expected, observed, tolerance)


def endpoint_control(payload: Mapping[str, Any], *, tolerance: float = 0.01) -> dict[str, Any]:
    """Check the persisted endpoint reconstruction error independently."""
    try:
        error = _number(payload, "endpoint_reconstruction_error")
    except KeyError as exc:
        return _unavailable("endpoint", f"missing {exc.args[0]}", tolerance)
    return _result("endpoint", 0.0, error, tolerance)


def independent_controls(
    payload: Mapping[str, Any],
    *,
    tolerance: float = 0.01,
    calculators: Mapping[str, Callable[..., dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Execute all Phase 3 controls, returning one auditable result per control."""
    if not isfinite(float(tolerance)) or float(tolerance) < 0:
        raise ValueError("tolerance must be finite and nonnegative")
    selected = dict(calculators or {})
    factories = (
        ("position", selected.get("position", position_control)),
        ("economic", selected.get("economic", economic_control)),
        ("desk", selected.get("desk", desk_control)),
        ("endpoint", selected.get("endpoint", endpoint_control)),
    )
    controls = tuple(factory(payload, tolerance=tolerance) for _, factory in factories)
    failures = [item for item in controls if item["status"] == "FAIL"]
    unavailable = [item for item in controls if item["status"] == "UNAVAILABLE"]
    residuals = [
        abs(float(item["residual"]))
        for item in controls
        if item["residual"] is not None
    ]
    return {
        "controls": list(controls),
        "status": "FAIL" if failures else ("PASS_WITH_UNAVAILABLE" if unavailable else "PASS"),
        "failures": [item["control"] for item in failures],
        "unavailable": [item["control"] for item in unavailable],
        "net_residual": sum(
            float(item["residual"])
            for item in controls
            if item["residual"] is not None
        ),
        "gross_residual": sum(residuals),
    }
