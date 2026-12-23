"""Deterministic, fully offline Phase 4 educational IPV challenge."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from derivpricing.pnl.demo import _market, _trade
from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade

from .models import Mark
from .service import ValuationControlService
from .tolerance import ToleranceEngine, TolerancePolicy

DEMO_CASES = (
    {"id": 1, "name": "Clean European option within tolerance", "instrument": "european"},
    {"id": 2, "name": "European option with stale underlying spot", "instrument": "european"},
    {"id": 3, "name": "European option 3-vol-point IV difference", "instrument": "european"},
    {"id": 4, "name": "European option incorrect interest-rate curve", "instrument": "european"},
    {"id": 5, "name": "European option omitted dividends", "instrument": "european"},
    {"id": 6, "name": "American early exercise premium omitted", "instrument": "american"},
    {"id": 7, "name": "American discrete dividend treatment", "instrument": "american"},
    {"id": 8, "name": "Digital incorrect cash payout", "instrument": "digital"},
    {"id": 9, "name": "Digital incorrect call/put direction", "instrument": "digital"},
    {"id": 10, "name": "Asian missing historical fixing", "instrument": "asian"},
    {"id": 11, "name": "Asian incorrect averaging schedule", "instrument": "asian"},
    {"id": 12, "name": "Barrier unrecorded confirmed breach", "instrument": "barrier"},
    {"id": 13, "name": "Barrier monitoring mismatch", "instrument": "barrier"},
    {"id": 14, "name": "Lookback incorrect historical maximum", "instrument": "lookback"},
    {"id": 15, "name": "Basket incorrect correlation", "instrument": "basket"},
    {"id": 16, "name": "Basket incorrect constituent weights", "instrument": "basket"},
    {"id": 17, "name": "Variance swap variance-point units", "instrument": "variance_swap"},
    {"id": 18, "name": "Variance swap missing observations", "instrument": "variance_swap"},
    {"id": 19, "name": "Autocallable omitted memory coupon", "instrument": "autocallable"},
    {"id": 20, "name": "Autocallable after confirmed redemption", "instrument": "autocallable"},
    {
        "id": 21,
        "name": "Convertible materially different credit spread",
        "instrument": "convertible",
    },
    {"id": 22, "name": "Convertible incorrect conversion ratio", "instrument": "convertible"},
    {"id": 23, "name": "Convertible clean versus dirty mismatch", "instrument": "convertible"},
    {"id": 24, "name": "Offsetting material differences", "instrument": "european"},
    {"id": 25, "name": "Missing reliable independent source", "instrument": "european"},
)

_AS_OF = "2026-01-02"
_TIMESTAMP = f"{_AS_OF}T16:00:00+00:00"


def demo_cases() -> tuple[dict[str, Any], ...]:
    return tuple(dict(item) for item in DEMO_CASES)


def _case_trade(case: dict[str, Any], suffix: str = "T1") -> Trade:
    trade_id = f"ipv-demo-{case['id']}-{suffix}"
    instrument = case["instrument"]
    if instrument in {
        "european", "asian", "barrier", "basket", "variance_swap",
        "autocallable", "convertible",
    }:
        return replace(
            _trade(case, trade_id=trade_id),
            portfolio_id=f"ipv-demo-{case['id']}",
        )
    common = {
        "trade_id": trade_id,
        "instrument": instrument,
        "ticker": "DEMO",
        "quantity": 1.0,
        "side": "long",
        "portfolio_id": f"ipv-demo-{case['id']}",
        "metadata": {"demo": True},
    }
    if instrument == "american":
        return Trade(
            **common,
            terms={"strike": 100.0, "days": 30, "option_type": "put"},
            pricing={
                "engine": "binomial",
                "vol_model": "manual",
                "vol": 0.25,
                "steps": 50,
            },
        )
    if instrument == "digital":
        return Trade(
            **common,
            terms={
                "strike": 100.0,
                "days": 30,
                "option_type": "call",
                "payout_type": "cash",
                "payout": 10.0,
            },
            pricing={"engine": "bsm", "vol_model": "manual", "vol": 0.25},
        )
    if instrument == "lookback":
        return Trade(
            **common,
            terms={
                "strike": 100.0,
                "days": 30,
                "option_type": "call",
                "historical_extreme": 101.0,
            },
            pricing={"engine": "analytic", "vol_model": "manual", "vol": 0.25},
        )
    raise ValueError(f"Unsupported demo instrument {instrument}")


def _markets(case_id: int, *, spot: float = 100.0) -> dict[str, Any]:
    markets = {
        "DEMO": _market(
            case_id, f"ipv-{case_id}-demo", as_of=_AS_OF, spot=spot
        )
    }
    if case_id in {15, 16, 19, 20}:
        markets["DEMO2"] = _market(
            case_id, f"ipv-{case_id}-demo-2", ticker="DEMO2", as_of=_AS_OF, spot=102
        )
    return markets


def _independent_trade(trade: Trade, case_id: int) -> tuple[Trade, dict[str, Any]]:
    terms = dict(trade.terms)
    pricing = dict(trade.pricing)
    market_changes: dict[str, Any] = {}
    if case_id == 2:
        market_changes["spot"] = 98.0
    elif case_id == 3:
        pricing["vol"] = 0.28
    elif case_id == 4:
        pricing["rate"] = 0.01
    elif case_id == 5:
        pricing["dividend_yield"] = 0.0
    elif case_id == 6:
        pricing["engine"] = "pde"
    elif case_id == 7:
        pricing["dividend_yield"] = 0.03
    elif case_id == 8:
        terms["payout"] = 5.0
    elif case_id == 9:
        terms["option_type"] = "put"
    elif case_id == 10:
        terms["past_fixings"] = (101.0,)
    elif case_id == 11:
        terms["fixing_days"] = tuple(range(15, 30))
    elif case_id == 12:
        terms["already_hit"] = True
    elif case_id == 13:
        pricing["engine"] = "mc"
        pricing["bridge"] = False
        pricing["paths"] = 2_000
        pricing["steps"] = 30
        pricing["seed"] = 42
    elif case_id == 14:
        terms["historical_extreme"] = 108.0
    elif case_id == 15:
        pricing["correlation"] = [[1.0, 0.9], [0.9, 1.0]]
    elif case_id == 16:
        terms["weights"] = (0.8, 0.2)
    elif case_id == 17:
        terms["strike_vol"] = 0.23
    elif case_id == 18:
        terms["observations"] = 20
    elif case_id == 19:
        terms["coupon"] = 0.01
    elif case_id == 20:
        terms["observation_days"] = (1,)
        terms["first_call"] = 1
    elif case_id == 21:
        pricing["spread"] = 0.04
    elif case_id == 22:
        terms["conversion_ratio"] = 1.0
    elif case_id == 23:
        pricing["clean_price"] = False
    return replace(trade, terms=terms, pricing=pricing), market_changes


def run_case(case_id: int) -> dict[str, Any]:
    case = dict(next(item for item in DEMO_CASES if item["id"] == int(case_id)))
    trade = _case_trade(case)
    independent_trade, market_changes = _independent_trade(trade, case_id)
    desk_engine = PortfolioEngine(markets=_markets(case_id))
    independent_engine = PortfolioEngine(
        markets=_markets(case_id, spot=market_changes.get("spot", 100.0))
    )
    portfolio = Portfolio(
        portfolio_id=trade.portfolio_id or f"ipv-demo-{case_id}",
        name=f"FoMo Equity IPV Case {case_id}",
        trades=[trade],
    )
    desk_price = desk_engine.valuation(trade).positions[0].unit_value
    marks = []
    if case_id != 25:
        independent_price = independent_engine.valuation(independent_trade).positions[0].unit_value
        if case_id == 23:
            independent_price += trade.terms["face"] * trade.terms["coupon_rate"] / 2
        marks.append(
            Mark(
                source_id=f"offline-fixture-{case_id}",
                source_type="SYNTHETIC",
                trade_id=trade.trade_id,
                observation_timestamp=_TIMESTAMP,
                valuation_timestamp=_TIMESTAMP,
                currency=trade.currency,
                price=independent_price,
                multiplier=trade.multiplier,
                instrument_id=trade.instrument,
                source_quality=0.8,
                independence="SYNTHETIC_EDUCATIONAL_REFERENCE",
                calibration_lineage=(
                    "PortfolioEngine",
                    "existing pricing adapter",
                    "offline synthetic scenario",
                ),
            )
        )
    policy = TolerancePolicy(
        absolute_price=0.001 if case_id != 1 else 0.1,
        absolute_money=0.1 if case_id != 1 else 25.0,
        relative_price=1e-6 if case_id != 1 else 0.02,
        exposure_basis_points=0.001 if case_id != 1 else 25.0,
        materiality=0.1,
    )
    if case_id == 24:
        second = replace(
            trade,
            trade_id=f"{trade.trade_id}-offset",
            side="short",
            pricing={**trade.pricing, "vol": 0.22},
        )
        portfolio.trades.append(second)
        first_price = desk_engine.valuation(trade).positions[0].unit_value
        second_price = desk_engine.valuation(second).positions[0].unit_value
        first_reference = independent_engine.valuation(
            replace(trade, pricing={**trade.pricing, "vol": 0.28})
        ).positions[0].unit_value
        second_reference = independent_engine.valuation(
            replace(second, pricing={**trade.pricing, "vol": 0.25})
        ).positions[0].unit_value
        desk_price = first_price
        marks = [
            Mark(
                source_id="offline-offset-long",
                source_type="SYNTHETIC",
                trade_id=trade.trade_id,
                observation_timestamp=_TIMESTAMP,
                valuation_timestamp=_TIMESTAMP,
                price=first_reference,
                multiplier=trade.multiplier,
                instrument_id=trade.instrument,
                independence="SYNTHETIC_EDUCATIONAL_REFERENCE",
            ),
            Mark(
                source_id="offline-offset-short",
                source_type="SYNTHETIC",
                trade_id=second.trade_id,
                observation_timestamp=_TIMESTAMP,
                valuation_timestamp=_TIMESTAMP,
                price=second_reference,
                multiplier=second.multiplier,
                instrument_id=second.instrument,
                independence="SYNTHETIC_EDUCATIONAL_REFERENCE",
            ),
        ]
    payload = ValuationControlService(
        desk_engine, tolerance=ToleranceEngine((policy,))
    ).run(
        portfolio,
        (
            {
                trade.trade_id: desk_price,
                f"{trade.trade_id}-offset": second_price,
            }
            if case_id == 24
            else {trade.trade_id: desk_price}
        ),
        marks,
        valuation_timestamp=_TIMESTAMP,
        metadata={"demo_case": case_id, "demo_name": case["name"]},
    )
    payload["expected_finding"] = {
        "available": False,
        "instruction": "Reveal-only educational description; excluded from calculations.",
        "description": case["name"],
    }
    payload["raw_inputs"] = {
        "desk_trade": trade.to_dict(),
        "independent_trade": independent_trade.to_dict(),
        "market_changes": market_changes,
        "reference_marks": [
            __import__("dataclasses").asdict(mark) for mark in marks
        ],
        "tolerance_policy": {
            "absolute_price": policy.absolute_price,
            "absolute_money": policy.absolute_money,
            "relative_price": policy.relative_price,
            "exposure_basis_points": policy.exposure_basis_points,
            "materiality": policy.materiality,
        },
    }
    return payload


def run_all_cases() -> dict[str, Any]:
    cases = {int(case["id"]): run_case(int(case["id"])) for case in DEMO_CASES}
    return {
        "name": "FoMo — Equity Derivatives IPV Challenge",
        "case_count": len(cases),
        "cases": cases,
        "offline": True,
    }


def load_demo_portfolio(case_id: int = 1) -> Portfolio:
    trade = _case_trade(dict(DEMO_CASES[int(case_id) - 1]))
    return Portfolio(
        portfolio_id=trade.portfolio_id or f"ipv-demo-{case_id}",
        name=f"FoMo Equity IPV Case {case_id}",
        trades=[trade],
    )


def reset() -> dict[str, Any]:
    return {"reset": True, "cases": demo_cases()}
