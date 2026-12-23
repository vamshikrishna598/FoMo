"""Injected-input entry point for independent endpoint P&L."""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade

from .attribution import attribution_run
from .cashflows import CashEvent
from .contracts import AttributionSettings, PnLEndpoint, PnLEndpoints, PnLRun


def run_endpoints(
    run: PnLRun,
    opening_target: Portfolio | Trade,
    closing_target: Portfolio | Trade,
    opening_engine: PortfolioEngine,
    closing_engine: PortfolioEngine,
    events: Iterable[CashEvent | Mapping[str, Any]] = (),
    *,
    opening_snapshot_id: str | None = None,
    closing_snapshot_id: str | None = None,
    opening_timestamp: str | None = None,
    closing_timestamp: str | None = None,
    settings: AttributionSettings | None = None,
    moves: Mapping[str, Any] | None = None,
    market_base: Portfolio | Trade | None = None,
    desk_opening_value: float | None = None,
    desk_closing_value: float | None = None,
    reference_events: Iterable[CashEvent | Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run P&L using only explicitly injected endpoint engines and portfolios."""
    endpoints = PnLEndpoints(
        PnLEndpoint(
            opening_snapshot_id or run.opening_snapshot_id,
            opening_timestamp or run.opening_timestamp,
            opening_target,
            opening_engine,
        ),
        PnLEndpoint(
            closing_snapshot_id or run.closing_snapshot_id,
            closing_timestamp or run.closing_timestamp,
            closing_target,
            closing_engine,
        ),
    )
    return attribution_run(
        run,
        endpoints=endpoints,
        market_base=market_base,
        moves=moves,
        events=events,
        settings=settings,
        desk_opening_value=desk_opening_value,
        desk_closing_value=desk_closing_value,
        reference_events=reference_events,
    )


class PnLEngine:
    """Namespace facade for endpoint P&L with no hidden market factory."""

    run = staticmethod(run_endpoints)

    @staticmethod
    def attribution(
        run: PnLRun,
        opening_target: Portfolio | Trade,
        closing_target: Portfolio | Trade,
        opening_engine: PortfolioEngine,
        closing_engine: PortfolioEngine,
        events: Iterable[CashEvent | Mapping[str, Any]] = (),
        **kwargs: Any,
    ) -> dict[str, Any]:
        return run_endpoints(
            run,
            opening_target,
            closing_target,
            opening_engine,
            closing_engine,
            events,
            **kwargs,
        )


__all__ = ["PnLEngine", "run_endpoints"]
