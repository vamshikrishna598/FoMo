import pytest

from derivpricing.pnl import (
    AttributionSettings,
    CashEvent,
    PnLEndpoint,
    PnLEndpoints,
    PnLEngine,
    PnLRun,
    attribution_run,
    run_endpoints,
)
from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade


class RestoredMarket:
    ticker = "ABC"
    data_sources = {"spot": "restored-test"}
    resolved_market_inputs = {}

    def __init__(self, spot):
        self.spot = spot

    def get_rate(self, days):
        return 0.03

    def get_rate_with_source(self, days):
        return self.get_rate(days), "restored-test"

    def get_dividend_yield(self, days):
        return 0.01

    def get_dividend_yield_with_source(self, days):
        return self.get_dividend_yield(days), "restored-test"

    def get_iv(self, *args, **kwargs):
        return 0.20


def endpoint(snapshot_id, timestamp, spot):
    trade = Trade(
        "option",
        "european",
        "ABC",
        terms={"strike": 100.0, "days": 30, "option_type": "call"},
        pricing={"engine": "bsm", "vol_model": "manual", "vol": 0.20},
    )
    portfolio = Portfolio(trades=[trade])
    return PnLEndpoint(
        snapshot_id,
        timestamp,
        portfolio,
        PortfolioEngine(markets={"ABC": RestoredMarket(spot)}),
        market_snapshot_ids={"ABC": f"{snapshot_id}-ABC"},
    )


def test_endpoint_run_uses_independent_pv_and_signed_events():
    opening = endpoint("open", "2025-01-01T00:00:00Z", 100.0)
    closing = endpoint("close", "2025-01-02T00:00:00Z", 108.0)
    run = PnLRun("open", "close", opening.timestamp, closing.timestamp)
    event = CashEvent("coupon", "coupon", "2025-01-02", amount=2.5)

    result = attribution_run(
        run,
        endpoints=PnLEndpoints(opening, closing),
        events=(event,),
        settings=AttributionSettings(method="greek"),
        desk_opening_value=50.0,
        desk_closing_value=61.0,
    )

    expected = result["closing_value"] - result["opening_value"] + 2.5
    assert result["economic_pnl"] == pytest.approx(expected)
    assert result["explained_pnl"] + result["economic_residual"] == pytest.approx(
        result["economic_pnl"]
    )
    assert result["endpoint_reconstruction_error"] == pytest.approx(0.0)
    assert result["desk_pnl"] == pytest.approx(13.5)
    assert result["event_rows"][0]["event_id"] == "coupon"
    assert [row["snapshot_id"] for row in result["trade_rows"]] == ["open", "close"]


def test_endpoint_input_rejects_unknown_snapshot_and_missing_restored_market():
    valid = endpoint("open", "2025-01-01", 100.0)
    with pytest.raises(ValueError, match="opening_snapshot_id"):
        attribution_run(
            PnLRun("wrong", "close", "2025-01-01", "2025-01-02"),
            endpoints=PnLEndpoints(
                valid, endpoint("close", "2025-01-02", 101.0)
            ),
        )

    trade = valid.target.trades[0]
    with pytest.raises(ValueError, match="restored markets"):
        PnLEndpoint(
            "missing",
            "2025-01-03",
            trade,
            PortfolioEngine(markets={}),
        )


def test_endpoint_holdings_are_detached_from_the_source_portfolio():
    portfolio = Portfolio(
        trades=[
            Trade(
                "option",
                "european",
                "ABC",
                terms={"strike": 100.0, "days": 30, "option_type": "call"},
                pricing={"engine": "bsm", "vol_model": "manual", "vol": 0.20},
            )
        ]
    )
    restored = PnLEndpoint(
        "open",
        "2025-01-01",
        portfolio,
        PortfolioEngine(markets={"ABC": RestoredMarket(100.0)}),
    )
    portfolio.trades.clear()
    assert len(restored.target.trades) == 1


def test_injected_engine_entry_points_preserve_independent_identity():
    opening = endpoint("open", "2025-01-01", 100.0)
    closing = endpoint("close", "2025-01-02", 105.0)
    run = PnLRun("open", "close", opening.timestamp, closing.timestamp)
    args = (
        run,
        opening.target,
        closing.target,
        opening.engine,
        closing.engine,
    )
    direct = run_endpoints(*args)
    facade = PnLEngine.run(*args)
    assert direct == facade
    assert direct["controls"]["controls"][0]["residual"] == pytest.approx(0.0)
