"""Portfolio IPv driven by PortfolioEngine, never by duplicate formulas."""

from __future__ import annotations

from collections import defaultdict
from statistics import median, pstdev
from typing import Any, Iterable, Mapping

from derivpricing.portfolio import PortfolioEngine, Trade

from .models import ControlStatus, IndependenceClass, IPVResult, Mark, QuoteConvention
from .tolerance import ToleranceEngine


def independent_consensus(
    marks: Iterable[Mark],
    *,
    position_scale: float | None = None,
    par_value: float | None = None,
) -> dict[str, Any]:
    usable = list(marks)
    if not usable:
        return {
            "median": None,
            "weighted": None,
            "dispersion": None,
            "outliers": (),
            "count": 0,
            "reliability": 0.0,
        }
    prices = []
    for mark in usable:
        price = mark.unit_price
        if mark.quote_convention == QuoteConvention.POSITION_VALUE:
            if position_scale is None or position_scale == 0:
                raise ValueError("position quote conversion requires a nonzero position scale")
            price /= abs(position_scale)
        elif mark.quote_convention == QuoteConvention.PERCENT_OF_PAR:
            if par_value is None:
                raise ValueError("percent-of-par quote conversion requires par_value")
            price *= par_value / 100.0
        prices.append(price)
    weights = [max(float(mark.source_quality), 0.0) for mark in usable]
    weighted = (
        sum(price * weight for price, weight in zip(prices, weights)) / sum(weights)
        if sum(weights)
        else median(prices)
    )
    dispersion = pstdev(prices) if len(prices) > 1 else 0.0
    med = median(prices)
    limit = max(3.0 * dispersion, 1e-12)
    outliers = tuple(
        mark.source_id for mark in usable if abs(mark.unit_price - med) > limit
    )
    independent = [
        mark
        for mark in usable
        if mark.independence
        not in {
            IndependenceClass.SHARED_MARKET_INPUTS,
            IndependenceClass.INTERNAL_CONSISTENCY_CHECK,
        }
    ]
    return {
        "median": float(med),
        "weighted": float(weighted),
        "dispersion": float(dispersion),
        "outliers": outliers,
        "count": len(usable),
        "reliability": sum(weights) / len(weights),
        "independent_count": len(independent),
    }


def model_mark(
    engine: PortfolioEngine,
    trade: Trade,
    *,
    source_id: str = "portfolio-engine",
    valuation_timestamp: str,
    independence: str = IndependenceClass.INDEPENDENT_IMPLEMENTATION.value,
) -> Mark:
    unit = engine.valuation(trade).positions[0].unit_value
    return Mark(
        source_id=source_id,
        source_type="INDEPENDENT_MODEL",
        trade_id=trade.trade_id,
        observation_timestamp=valuation_timestamp,
        valuation_timestamp=valuation_timestamp,
        currency=trade.currency,
        quote_convention=QuoteConvention.PER_UNIT,
        price=float(unit),
        multiplier=trade.multiplier,
        instrument_id=trade.instrument,
        source_quality=1.0,
        independence=independence,
        calibration_lineage=("PortfolioEngine", "existing pricing adapter"),
    )


def verify_trade(
    trade: Trade,
    desk_price: float,
    marks: Iterable[Mark],
    *,
    tolerance: ToleranceEngine,
    portfolio_id: str = "",
) -> IPVResult:
    supplied = (marks,) if isinstance(marks, Mark) else marks
    raw = tuple(mark for mark in supplied if mark.trade_id == trade.trade_id)
    consensus = independent_consensus(
        raw,
        position_scale=trade.signed_quantity * trade.multiplier,
        par_value=trade.terms.get("face", trade.terms.get("notional")),
    )
    independent = consensus["weighted"]
    desk_value = float(desk_price) * trade.signed_quantity * trade.multiplier
    position_value = (
        None
        if independent is None
        else independent * trade.signed_quantity * trade.multiplier
    )
    difference = None if position_value is None else position_value - desk_value
    unit_difference = None if independent is None else independent - desk_price
    spread_marks = [mark for mark in raw if mark.spread is not None]
    spread = min((mark.spread or 0.0) for mark in spread_marks) if spread_marks else None
    inside = (
        None
        if not spread_marks
        else any(
            mark.bid is not None
            and mark.ask is not None
            and mark.bid <= desk_price <= mark.ask
            for mark in spread_marks
        )
    )
    spread_normalized = (
        None
        if unit_difference is None or spread in (None, 0.0)
        else abs(unit_difference) / spread
    )
    source = ",".join(sorted({mark.source_id for mark in raw}))
    policy = tolerance.select(
        product=trade.instrument,
        underlying=trade.ticker or "",
        portfolio=portfolio_id,
        source=source,
        model=trade.pricing.get("engine", ""),
    )
    status, rule = tolerance.assess(
        desk_price=desk_price,
        independent_price=independent,
        position_difference=difference,
        gross_exposure=abs(desk_value),
        spread=spread,
        policy=policy,
    )
    classes = {mark.independence.value for mark in raw}
    independence = (
        "UNAVAILABLE"
        if not classes
        else " / ".join(sorted(classes))
    )
    if (
        independent is not None
        and raw
        and consensus["independent_count"] == 0
        and status != ControlStatus.UNAVAILABLE.value
    ):
        status = ControlStatus.REVIEW.value
        rule += "; all reference marks disclose shared or internal inputs"
    return IPVResult(
        trade_id=trade.trade_id,
        instrument=trade.instrument,
        signed_quantity=trade.signed_quantity,
        multiplier=trade.multiplier,
        currency=trade.currency,
        desk_unit_price=float(desk_price),
        independent_unit_price=independent,
        desk_position_value=desk_value,
        independent_position_value=position_value,
        signed_difference=difference,
        absolute_difference=None if difference is None else abs(difference),
        relative_difference=(
            None if unit_difference is None else abs(unit_difference) / max(abs(desk_price), 1e-8)
        ),
        unit_price_difference=unit_difference,
        exposure_basis_points=(
            None
            if difference is None
            else abs(difference) * 10_000 / max(abs(desk_value), 1e-8)
        ),
        inside_spread=inside,
        spread_normalized_discrepancy=spread_normalized,
        mark_dispersion=consensus["dispersion"],
        source_count=consensus["count"],
        source_reliability=float(consensus["reliability"]),
        independence=independence,
        status=status,
        policy_id=policy.policy_id,
        rule=rule,
        raw_marks=raw,
    )


def verify_portfolio(
    trades: Iterable[Trade],
    desk_marks: Mapping[str, float],
    independent_marks: Iterable[Mark],
    *,
    tolerance: ToleranceEngine | None = None,
    portfolio_id: str = "",
) -> tuple[IPVResult, ...]:
    indexed: dict[str, list[Mark]] = defaultdict(list)
    for mark in independent_marks:
        indexed[mark.trade_id].append(mark)
    engine = tolerance or ToleranceEngine()
    return tuple(
        verify_trade(
            trade,
            float(desk_marks[trade.trade_id]),
            indexed[trade.trade_id],
            tolerance=engine,
            portfolio_id=portfolio_id,
        )
        for trade in trades
        if trade.trade_id in desk_marks
    )
