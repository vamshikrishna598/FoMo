from dataclasses import replace

import pytest

from derivpricing.instruments.equity.AmericanOption import AmericanOption
from derivpricing.portfolio import PortfolioEngine
from derivpricing.risk import portfolio_greeks
from phase2b_validation.cross_module_baseline import (
    _load_archive_payload,
    direct_greeks,
    frozen_markets,
    representative_trades,
)


def _phase2b_engine() -> PortfolioEngine:
    return PortfolioEngine(
        markets=frozen_markets(_load_archive_payload()),
        as_of="2025-01-02",
        correlations={("ALPHA", "BETA"): [[1.0, 0.35], [0.35, 1.0]]},
    )


def test_lsm_schedule_is_reproducible_and_reduces_policy_bias():
    option = AmericanOption(100.0, 365, "put")
    reference = option.price_binomial(100.0, 0.03, 0.25, 1000, 0.01)

    coarse = option.price_lsm(
        100.0, 0.03, 0.25, 8_000, 1234, 30, 0.01, 4_000, True
    )
    fine = option.price_lsm(
        100.0, 0.03, 0.25, 8_000, 1234, 120, 0.01, 4_000, True
    )
    repeated = option.price_lsm(
        100.0, 0.03, 0.25, 8_000, 1234, 120, 0.01, 4_000, True
    )

    assert fine == repeated
    assert abs(fine.price - reference) < abs(coarse.price - reference)
    assert abs(fine.price - 8.998353736211469) < 1e-12


@pytest.mark.parametrize(
    ("instrument", "matched_bump"),
    (
        ("american", 0.005),
        ("asian", 0.005),
        ("autocallable", 0.01),
        ("convertible", 0.02),
    ),
)
def test_cross_module_deltas_match_at_direct_product_bump(
    instrument: str, matched_bump: float
):
    trade = next(
        item for item in representative_trades() if item.instrument == instrument
    )
    engine = _phase2b_engine()
    direct = direct_greeks(trade, engine)
    risk = portfolio_greeks(
        trade,
        engine,
        spot_step=matched_bump,
        higher_order=False,
    )
    scale = trade.signed_quantity * trade.multiplier
    if isinstance(direct["delta"], list):
        expected = sum(direct["delta"]) * scale
        actual = sum(risk["delta"].values())
    else:
        expected = direct["delta"] * scale
        actual = risk["delta"]

    assert actual == pytest.approx(expected, rel=2e-7, abs=2e-7)


@pytest.mark.parametrize("instrument", ("american", "convertible"))
def test_q_alias_is_used_by_adapter_and_bumped_by_risk(instrument: str):
    trade = next(
        item for item in representative_trades() if item.instrument == instrument
    )
    pricing = dict(trade.pricing)
    pricing["q"] = pricing.pop("dividend_yield")
    trade = replace(trade, pricing=pricing)
    engine = _phase2b_engine()

    price = engine.valuation(trade).positions[0].unit_value
    alternate = replace(
        trade,
        pricing={**trade.pricing, "q": float(trade.pricing["q"]) + 0.005},
    )
    alternate_price = engine.valuation(alternate).positions[0].unit_value
    greeks = portfolio_greeks(trade, engine, higher_order=False)

    assert alternate_price != pytest.approx(price)
    assert abs(greeks["dividend_delta"]) > 1e-5
