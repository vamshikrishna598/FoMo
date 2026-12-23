"""Reusable deterministic service facade for portfolio valuation control."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from derivpricing.portfolio import Portfolio, PortfolioEngine
from derivpricing.portfolio.serialization import json_safe

from .exceptions import ControlError, ControlException
from .hierarchy import assess_hierarchy
from .independent_pricing import model_mark, verify_trade
from .market_quality import assess_market
from .models import ControlRun, Mark
from .storage import ValuationControlStore
from .tolerance import ToleranceEngine, policy_from_mapping

EDUCATIONAL_LIMITATIONS = (
    "Policies and hierarchy are educational examples, not regulatory requirements "
    "or certified accounting classifications.",
    "A second call to the same PortfolioEngine with shared inputs is an internal "
    "consistency check, not independent price verification.",
    "Qualitative market-data warnings do not assert an invented monetary impact.",
)


class ValuationControlService:
    def __init__(
        self,
        engine: PortfolioEngine,
        *,
        tolerance: ToleranceEngine | None = None,
        store: ValuationControlStore | None = None,
    ) -> None:
        self.engine = engine
        self.tolerance = tolerance or ToleranceEngine()
        self.store = store

    def run(
        self,
        portfolio: Portfolio,
        desk_marks: Mapping[str, float],
        independent_marks: Iterable[Mark] = (),
        *,
        valuation_timestamp: str | None = None,
        add_model_marks: bool = False,
        market_evidence: Mapping[str, Mapping[str, bool]] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        timestamp = valuation_timestamp or datetime.now(timezone.utc).isoformat()
        marks = tuple(independent_marks)
        trades = tuple(portfolio.open_trades)
        by_trade: dict[str, list[Mark]] = {trade.trade_id: [] for trade in trades}
        for mark in marks:
            if mark.trade_id not in by_trade:
                raise ControlError(f"mark refers to unknown trade {mark.trade_id}")
            by_trade[mark.trade_id].append(mark)
        if add_model_marks:
            for trade in trades:
                by_trade[trade.trade_id].append(
                    model_mark(
                        self.engine,
                        trade,
                        valuation_timestamp=timestamp,
                        independence="INTERNAL_CONSISTENCY_CHECK",
                    )
                )
        results = []
        for trade in trades:
            if trade.trade_id not in desk_marks:
                raise ControlError(f"desk mark missing for trade {trade.trade_id}")
            results.append(
                verify_trade(
                    trade,
                    float(desk_marks[trade.trade_id]),
                    by_trade[trade.trade_id],
                    tolerance=self.tolerance,
                    portfolio_id=portfolio.portfolio_id,
                )
            )
        desk = sum(item.desk_position_value for item in results)
        available = [item for item in results if item.independent_position_value is not None]
        independent = (
            sum(item.independent_position_value or 0.0 for item in available)
            if len(available) == len(results)
            else None
        )
        net = None if independent is None else independent - desk
        hierarchy_rows = []
        evidence = market_evidence or {}
        for trade in trades:
            ticker = trade.ticker or ""
            hierarchy_rows.append(
                assess_hierarchy(
                    trade,
                    by_trade[trade.trade_id],
                    evidence.get(
                        trade.trade_id,
                        evidence.get(ticker, {"spot": True, "volatility": True, "rates": True}),
                    ),
                )
            )
        markets = {
            ticker: self.engine.context.market(ticker)
            for ticker in sorted({name for trade in trades for name in trade.tickers})
            if ticker
        }
        quality = assess_market(markets, trades, as_of=timestamp)
        exceptions: list[dict[str, Any]] = []
        for item in results:
            if item.status in {"REVIEW", "FAIL", "UNAVAILABLE"}:
                exception = ControlException(
                    run_id="pending",
                    trade_id=item.trade_id,
                    portfolio_id=portfolio.portfolio_id,
                    severity="HIGH" if item.status == "FAIL" else "MEDIUM",
                    monetary_impact=item.absolute_difference,
                    description=(
                        "Missing independent mark"
                        if item.status == "UNAVAILABLE"
                        else "Independent valuation discrepancy"
                    ),
                    supporting_evidence={"status": item.status, "rule": item.rule},
                )
                exceptions.append(json_safe(asdict(exception)))
        status = (
            "FAIL"
            if any(item.status == "FAIL" for item in results)
            else "UNAVAILABLE"
            if any(item.status == "UNAVAILABLE" for item in results)
            else "REVIEW"
            if any(item.status == "REVIEW" for item in results)
            else "PASS"
        )
        canonical = {
            "portfolio": portfolio.to_dict(),
            "desk_marks": dict(desk_marks),
            "independent_marks": marks,
            "policies": [asdict(item) for item in self.tolerance.policies],
            "valuation_timestamp": timestamp,
        }
        digest = hashlib.sha256(
            json.dumps(json_safe(canonical), sort_keys=True, allow_nan=False).encode()
        ).hexdigest()
        run = ControlRun(
            run_id=uuid4().hex,
            portfolio_id=portfolio.portfolio_id,
            created_at=datetime.now(timezone.utc).isoformat(),
            valuation_timestamp=timestamp,
            currency=portfolio.currency,
            results=tuple(results),
            desk_value=desk,
            independent_value=independent,
            net_discrepancy=net,
            gross_discrepancy=sum(item.absolute_difference or 0.0 for item in results),
            verified_count=len(available),
            verified_value=sum(abs(item.desk_position_value) for item in available),
            missing_marks=len(results) - len(available),
            status=status,
            market_quality=quality,
            reconciliations=tuple(
                {
                    "trade_id": item.trade_id,
                    "desk_position_value": item.desk_position_value,
                    "independent_position_value": item.independent_position_value,
                    "observed_difference": item.signed_difference,
                    "desk_mark_recreation_error": None,
                    "independent_recreation_error": None,
                    "market_input_difference": None,
                    "model_difference": None,
                    "numerical_difference": None,
                    "remaining_unexplained_difference": item.signed_difference,
                    "factor_steps": (),
                    "provenance": {
                        "desk": "caller/imported desk mark",
                        "independent": [
                            {
                                "source_id": mark.source_id,
                                "source_type": mark.source_type.value,
                                "independence": mark.independence.value,
                            }
                            for mark in by_trade[item.trade_id]
                        ],
                    },
                    "status": (
                        "UNAVAILABLE"
                        if item.independent_position_value is None
                        else "OBSERVED_ENDPOINTS_ONLY"
                    ),
                    "limitation": (
                        "Factor decomposition requires paired desk and independent "
                        "pricing input sets; the observed mark discrepancy is not "
                        "fabricated into factor contributions."
                    ),
                }
                for item in results
            ),
            hierarchy=tuple(hierarchy_rows),
            exceptions=tuple(exceptions),
            limitations=EDUCATIONAL_LIMITATIONS,
            input_hash=digest,
            metadata=dict(metadata or {}),
        )
        payload = {"run": json_safe(run)}
        for exception in payload["run"]["exceptions"]:
            exception["run_id"] = run.run_id
        if self.store is not None:
            self.store.save(payload)
        return payload

    @staticmethod
    def tolerance_policies(payload: Iterable[Mapping[str, Any]]) -> ToleranceEngine:
        return ToleranceEngine(policy_from_mapping(item) for item in payload)

