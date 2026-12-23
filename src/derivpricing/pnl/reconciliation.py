"""Portfolio/trade reconciliation controls."""

from __future__ import annotations

from typing import Any, Mapping


def reconciliation_metrics(
    trade_targets: Mapping[str, float],
    trade_explained: Mapping[str, float],
    *,
    tolerance: float = 0.01,
) -> dict[str, Any]:
    if float(tolerance) < 0:
        raise ValueError("tolerance must be nonnegative")
    if set(trade_targets) != set(trade_explained):
        raise ValueError("trade target and explained populations must match")
    rows = []
    for trade_id in sorted(trade_targets):
        target = float(trade_targets[trade_id])
        explained = float(trade_explained[trade_id])
        residual = target - explained
        rows.append({
            "trade_id": trade_id,
            "target": target,
            "explained": explained,
            "residual": residual,
            "net_residual": residual,
            "gross_residual": abs(residual),
            "status": "PASS" if abs(residual) <= tolerance else "REVIEW",
        })
    gross_target = sum(abs(float(value)) for value in trade_targets.values())
    gross_residual = sum(abs(float(row["residual"])) for row in rows)
    return {
        "rows": rows,
        "net_residual": sum(float(row["residual"]) for row in rows),
        "gross_residual": gross_residual,
        "absolute_residual": gross_residual,
        "maximum_residual": max((abs(float(row["residual"])) for row in rows), default=0.0),
        "gross_residual_ratio": (
            gross_residual / gross_target if gross_target > tolerance else None
        ),
        "breaches": [row for row in rows if row["status"] != "PASS"],
    }
