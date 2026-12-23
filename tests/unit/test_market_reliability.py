from datetime import date

import pandas as pd
import pytest

from derivpricing.marketdata.quality import (
    clean_option_chain_with_funnel,
    volatility_capability_matrix,
)
from derivpricing.marketdata.resolution import (
    MarketDataResolutionPolicy,
    create_demo_snapshot,
    resolve_market_snapshot,
)
from derivpricing.marketdata.snapshot import MarketSnapshot


def _row(symbol, strike, bid, ask, **values):
    return {
        "contractSymbol": symbol,
        "strike": strike,
        "bid": bid,
        "ask": ask,
        "contractSize": "REGULAR",
        "currency": "USD",
        "lastTradeDate": pd.Timestamp("2025-01-01T16:00:00Z"),
        **values,
    }


def test_quote_funnel_retains_locked_and_records_every_rejection():
    raw = pd.DataFrame(
        [
            _row("TEST260131C00100000", 100, 1.0, 1.0),
            _row("TEST260131C00105000", 105, None, 1.1),
            _row("TEST260131P00095000", 95, 2.0, 1.9),
            _row("BAD", 0, -1.0, 0.0, currency="EUR"),
            _row("TEST250101C00100000", 100, 1.0, 1.2),
        ]
    )
    clean, report = clean_option_chain_with_funnel(raw, "2025-01-02")

    assert len(clean) == 1
    assert bool(clean.iloc[0].locked_market)
    assert report["summary"]["locked_markets"] == 1
    assert report["summary"]["crossed_markets"] == 1
    assert report["summary"]["expired_contracts"] == 1
    assert report["summary"]["non_usd_contracts"] == 1
    bad = next(row for row in report["rejections"] if row["contract_symbol"] == "BAD")
    assert bad["first_failure_stage"] == "contract"
    assert set(bad["rejection_reasons"]) == {
        "INVALID_SYMBOL",
        "NON_USD",
        "INVALID_STRIKE",
        "NEGATIVE_BID",
        "ZERO_ASK",
        "MISSING_EXPIRY",
    }
    assert report["reconciles"]


def test_forward_otm_checks_are_independent_and_never_use_last_price():
    rows = []
    for symbol, strike, bid, ask, side in (
        ("TEST260201C00110000", 110, 1.0, 1.1, "call"),
        ("TEST260201P00090000", 90, 2.0, 2.1, "put"),
        ("TEST260201C00090000", 90, 11.0, 11.1, "call"),
        ("TEST260201P00110000", 110, 9.0, 9.1, "put"),
    ):
        rows.append(
            {
                **_row(symbol, strike, bid, ask),
                "lastPrice": 1000.0,
                "optionType": side,
                "expirationDate": "2026-02-01",
            }
        )
    clean, _ = clean_option_chain_with_funnel(pd.DataFrame(rows), "2026-01-02")
    market = MarketSnapshot(
        "TEST",
        spot=100,
        option_chain=clean,
        rate_curve={"1M": 0.0, "1Y": 0.0},
        dividend_yield=0.0,
        mode="MANUAL",
        as_of="2026-01-02",
    )

    assert list(market.vols_df.strike) == [90.0, 110.0]
    assert all(value < 1000 for value in market.vols_df.mid)
    check = market.quote_funnel["forward_checks"][0]
    assert check["calls_below_forward"] == 1
    assert check["calls_above_forward"] == 1
    assert check["puts_below_forward"] == 1
    assert check["puts_above_forward"] == 1
    assert check["valid_otm_observations"] == 2


def test_source_eligibility_does_not_promote_one_quote_to_svi():
    one = create_demo_snapshot("TEST").vols_df.iloc[[0]].copy()
    matrix = volatility_capability_matrix(one)
    sources = {row["source"]: row for row in matrix["sources"]}

    assert sources["EXACT_MARKET_IV"]["eligible"]
    assert not sources["SVI"]["eligible"]
    assert not sources["LOCAL_VOLATILITY"]["eligible"]
    market = create_demo_snapshot("TEST")
    market.vols_df = one
    with pytest.raises(ValueError, match="SVI unavailable"):
        market.get_iv(100, 30, model="svi")


def test_no_otm_quote_preserves_snapshot_and_reports_unavailable_volatility():
    symbol = "TEST260201C00090000"
    clean, _ = clean_option_chain_with_funnel(
        pd.DataFrame([_row(symbol, 90, 11.0, 11.2)]),
        "2026-01-02",
    )
    market = MarketSnapshot(
        "TEST",
        spot=100,
        option_chain=clean,
        rate_curve={"1M": 0.0, "1Y": 0.0},
        dividend_yield=0.0,
        mode="MANUAL",
        as_of="2026-01-02",
    )

    assert market.spot == 100
    assert market.vols_df.empty
    assert market.quote_funnel["volatility"]["forward_otm_selected"] == 0
    assert market.get_volatility_capabilities()["svi_eligible_observations"] == 0


def test_snapshot_resolution_is_explicit_and_demo_is_labeled_synthetic():
    def live_factory(symbol):
        raise AssertionError(f"live used for {symbol}")

    snapshot = resolve_market_snapshot(
        "TEST",
        MarketDataResolutionPolicy("DEMO"),
        live_factory=live_factory,
    )
    assert snapshot.mode == "DEMO"
    assert snapshot.data_sources["spot"] == "SYNTHETIC_DEMO"
    assert any("SYNTHETIC DEMO" in item for item in snapshot.resolution_warnings)
    assert pd.Timestamp(snapshot.as_of).date() == date(2025, 1, 2)

    with pytest.raises(ValueError, match="requires a snapshot archive"):
        resolve_market_snapshot("TEST", "LAST_KNOWN_GOOD", live_factory=live_factory)
