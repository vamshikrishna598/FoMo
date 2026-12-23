"""Chart-ready term-structure traces at fixed moneyness."""

from __future__ import annotations

from typing import Any, Iterable

from .surface import default_days, evaluate_grid


def term_structure_traces(
    engine: Any,
    evaluator: Any = None,
    *,
    days: Iterable[float] | None = None,
    log_moneyness: float = 0.0,
    model: str = "model",
) -> list[dict[str, Any]]:
    if evaluator is None:
        from .calibration import term_structure_traces as isolated_term_traces

        return isolated_term_traces(
            engine,
            model,
            days=days,
            log_moneyness=log_moneyness,
        )
    expiries = default_days(engine) if days is None else [float(value) for value in days]
    rows = evaluate_grid(
        engine,
        evaluator,
        days=expiries,
        log_moneyness=[log_moneyness],
        points_per_smile=3,
    )
    return [
        {
            "name": f"{model.upper()} term structure (k={log_moneyness:g})",
            "model": model,
            "log_moneyness": float(log_moneyness),
            "x": [row["days"] for row in rows],
            "y": [row["volatility"] for row in rows],
            "mode": "lines",
            "errors": [row["error"] for row in rows],
        }
    ]
