"""Chart-ready volatility smile traces."""

from __future__ import annotations

from typing import Any, Iterable

from .surface import default_days, evaluate_grid, quote_frame


def smile_traces(
    engine: Any,
    evaluator: Any = None,
    *,
    days: Iterable[float] | None = None,
    points: int = 41,
    model: str = "model",
    log_moneyness: Iterable[float] | None = None,
) -> list[dict[str, Any]]:
    if evaluator is None:
        from .calibration import smile_traces as isolated_smile_traces

        return isolated_smile_traces(
            engine,
            model,
            days=days,
            points=points,
            log_moneyness=log_moneyness,
        )
    expiries = default_days(engine) if days is None else [float(value) for value in days]
    frame = quote_frame(engine)
    traces = []
    for day in expiries:
        observed = frame[frame.days == day].sort_values("log_moneyness")
        traces.append(
            {
                "name": f"Observed {day:g}d",
                "model": "observed",
                "days": float(day),
                "x": [float(value) for value in observed.log_moneyness],
                "y": [float(value) for value in observed.iv_mid],
                "mode": "markers",
            }
        )
        rows = evaluate_grid(
            engine,
            evaluator,
            days=[day],
            log_moneyness=log_moneyness,
            points_per_smile=points,
        )
        traces.append(
            {
                "name": f"{model.upper()} {day:g}d",
                "model": model,
                "days": float(day),
                "x": [row["log_moneyness"] for row in rows],
                "y": [row["volatility"] for row in rows],
                "mode": "lines",
                "errors": [row["error"] for row in rows],
            }
        )
    return traces
