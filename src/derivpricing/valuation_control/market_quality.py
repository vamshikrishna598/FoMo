"""Transparent market quality observations without invented monetary impact."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from derivpricing.portfolio import Trade


def assess_market(
    markets: dict[str, Any],
    trades: Iterable[Trade],
    *,
    as_of: datetime | str | None = None,
) -> tuple[dict[str, Any], ...]:
    cutoff = (
        datetime.fromisoformat(str(as_of))
        if as_of and "T" in str(as_of)
        else datetime.now(timezone.utc)
    )
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    issues: list[dict[str, Any]] = []
    for ticker, market in markets.items():
        affected = [
            trade.trade_id
            for trade in trades
            if ticker in trade.tickers
            or (trade.ticker and ticker == trade.ticker)
        ]
        spot = getattr(market, "spot", None)
        if spot is None:
            issues.append(_issue("MISSING_SPOT", ticker, affected, "HIGH"))
        chain = getattr(market, "option_chain", None)
        if chain is None or getattr(chain, "empty", False):
            issues.append(_issue("MISSING_OPTION_CHAIN", ticker, affected, "MEDIUM"))
        if getattr(market, "discount_curve", None) is None:
            issues.append(_issue("MISSING_YIELD_CURVE", ticker, affected, "HIGH"))
        if (
            getattr(market, "dividend_yield", None) is None
            and getattr(market, "dividend_curve", None) is None
            and getattr(market, "_supplied_dividend_schedule", None) is None
        ):
            issues.append(_issue("MISSING_DIVIDEND_ASSUMPTION", ticker, affected, "MEDIUM"))
        timestamps = getattr(market, "source_timestamps", {}) or {}
        for name, stamp in timestamps.items():
            try:
                observed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                if observed.tzinfo is None:
                    observed = observed.replace(tzinfo=timezone.utc)
                age_hours = (cutoff - observed).total_seconds() / 3600
                if age_hours > 24:
                    issues.append(
                        {
                            **_issue("STALE_QUOTE", ticker, affected, "MEDIUM"),
                            "input": name,
                            "age_hours": age_hours,
                            "remediation": (
                                "Refresh or explicitly approve the archived observation."
                            ),
                        }
                    )
            except (TypeError, ValueError):
                issues.append(
                    {
                        **_issue("INVALID_TIMESTAMP", ticker, affected, "HIGH"),
                        "input": name,
                    }
                )
        warnings = getattr(market, "data_quality_warnings", ()) or ()
        for warning in warnings:
            issues.append(
                {
                    **_issue("MARKET_DIAGNOSTIC", ticker, affected, "MEDIUM"),
                    "description": str(warning),
                }
            )
    return tuple(issues)


def _issue(code: str, ticker: str, affected: list[str], severity: str) -> dict[str, Any]:
    return {
        "code": code,
        "ticker": ticker,
        "affected_trades": affected,
        "affected_portfolio_value": None,
        "affected_gross_exposure": None,
        "estimated_valuation_sensitivity": None,
        "severity": severity,
        "description": code.replace("_", " ").title(),
        "remediation": "Review source availability and revalue after correcting the input.",
        "impact_basis": "QUALITATIVE_ONLY",
    }
