"""On-demand integration with the existing Phase 2 validation catalog."""

from __future__ import annotations

from typing import Any

from derivpricing.portfolio import Trade
from derivpricing.validation.catalog import run


def validate_trade(trade: Trade, *, fast_only: bool = True) -> tuple[dict[str, Any], ...]:
    """Expose existing validation evidence without rebuilding any pricing model."""
    rows = run(instrument=trade.instrument, fast_only=fast_only)
    result = []
    for row in rows:
        payload = row.to_dict()
        payload["trade_id"] = trade.trade_id
        payload["pricing_engine"] = getattr(row, "pricing_engine", None)
        payload["model_assumptions"] = getattr(row, "reference_methodology", None)
        payload["numerical_convergence"] = payload.get("convergence")
        result.append(payload)
    return tuple(result)
