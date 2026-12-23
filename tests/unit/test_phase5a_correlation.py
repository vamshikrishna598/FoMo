"""Phase 5A correlation provenance and historical-integrity regressions."""

import pandas as pd
import pytest

from derivpricing.instruments.equity.autocallable import Autocallable
from derivpricing.instruments.equity.basket import BasketOption
from derivpricing.instruments.equity.market_adapter import (
    estimate_historical_correlation,
    resolve_correlation,
)
from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.pnl import PnLEndpoint
from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade
from derivpricing.risk import MarketScenario, monte_carlo_loss_distribution
from derivpricing.risk.scenarios import shocked_engine


class RiskMarket:
    def __init__(self, ticker: str) -> None:
        self.ticker = ticker
        self.spot = 100.0
        self.resolved_market_inputs = {}
        self.data_sources = {"spot": "phase5a-test"}

    def get_rate(self, days):
        return 0.02

    def get_rate_with_source(self, days):
        return 0.02, "phase5a-test"

    def get_dividend_yield(self, days):
        return 0.01

    def get_dividend_yield_with_source(self, days):
        return 0.01, "phase5a-test"

    def get_iv(self, *args, **kwargs):
        return 0.2


def _portfolio() -> Portfolio:
    return Portfolio(
        trades=[
            Trade("a", "equity", "A", quantity=1.0),
            Trade("b", "equity", "B", quantity=1.0),
        ]
    )


def _engine() -> PortfolioEngine:
    return PortfolioEngine(markets={"A": RiskMarket("A"), "B": RiskMarket("B")})


def test_multi_asset_var_never_defaults_to_silent_identity():
    with pytest.raises(ValueError, match="requires.*correlation"):
        monte_carlo_loss_distribution(
            _portfolio(),
            _engine(),
            volatilities={"A": 0.2, "B": 0.2},
            samples=5,
            seed=1,
        )


def test_multi_asset_var_records_supplied_correlation_source_and_order():
    result = monte_carlo_loss_distribution(
        _portfolio(),
        _engine(),
        volatilities={"A": 0.2, "B": 0.25},
        correlation={"matrix": [[1.0, 0.4], [0.4, 1.0]], "source": "scenario"},
        samples=5,
        seed=1,
    )
    assert result.metadata["correlation_source"] == "scenario"
    assert result.metadata["correlation_metadata"]["ticker_order"] == ("A", "B")


@pytest.mark.parametrize(
    "matrix",
    [
        [[1.0, 1.2], [1.2, 1.0]],
        [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        [[1.0, 1.0 - 1e-12], [1.0 - 1e-12, 1.0]],
    ],
)
def test_var_rejects_invalid_dimension_psd_and_near_singular_matrices(matrix):
    with pytest.raises(ValueError):
        monte_carlo_loss_distribution(
            _portfolio(),
            _engine(),
            volatilities={"A": 0.2, "B": 0.2},
            correlation=matrix,
            samples=5,
            seed=1,
        )


def test_portfolio_and_scenario_paths_validate_correlation_ticker_order():
    engine = _engine()
    correlation = {
        "matrix": [[1.0, 0.3], [0.3, 1.0]],
        "ticker_order": ("B", "A"),
        "source": "scenario",
    }
    with pytest.raises(ValueError, match="order"):
        engine.context.correlation_for(("A", "B"), correlation)
    with pytest.raises(ValueError, match="order"):
        shocked_engine(
            _portfolio(),
            engine,
            MarketScenario(correlation=correlation),
        )


def test_historical_estimator_reports_window_return_method_and_missing_history():
    index = pd.date_range("2025-01-01", periods=8, freq="D")
    histories = pd.DataFrame(
        {
            "A": [100, 101, 100, 103, 102, 105, 104, 108],
            "B": [50, 51, 50, 52, 51, 53, 52, 55],
        },
        index=index,
    )
    matrix, metadata = estimate_historical_correlation(
        ["A", "B"],
        lookback=7,
        histories=histories,
        as_of="2025-01-08",
        return_method="simple",
        return_metadata=True,
    )
    assert matrix.shape == (2, 2)
    assert metadata["observations"] == 7
    assert metadata["return_method"] == "simple"
    assert metadata["window_end"].startswith("2025-01-08")
    with pytest.raises(ValueError, match="Missing historical prices"):
        estimate_historical_correlation(
            ["A", "B"], histories=histories[["A"]], lookback=3
        )


def test_resolver_rejects_order_mismatch_and_propagates_metadata():
    markets = [RiskMarket("A"), RiskMarket("B")]
    correlation = {
        "matrix": [[1.0, 0.2], [0.2, 1.0]],
        "ticker_order": ("A", "B"),
        "source": "archived_estimate",
        "window": "252D",
    }
    resolve_correlation(markets, correlation)
    assert markets[0].resolved_market_inputs["correlation"]["source"] == (
        "archived_estimate"
    )
    with pytest.raises(ValueError, match="order"):
        resolve_correlation(
            markets,
            {**correlation, "ticker_order": ("B", "A")},
        )


def test_archive_rejects_future_correlation_and_generates_no_live_history():
    option_chain = pd.DataFrame(
        {
            "days": [30],
            "strike": [100.0],
            "mid": [5.0],
            "bid": [4.9],
            "ask": [5.1],
            "option_type": ["call"],
            "expiry": [pd.Timestamp("2025-02-01")],
            "lastTradeDate": [pd.Timestamp("2025-01-02T12:00:00Z")],
        }
    )
    with pytest.raises(ValueError, match="after cutoff"):
        MarketSnapshot(
            "A",
            spot=100.0,
            option_chain=option_chain,
            rate_curve={"1Y": 0.02},
            dividend_yield=0.01,
            as_of="2025-01-02",
            mode="ARCHIVED",
            correlations={
                ("A", "B"): {
                    "matrix": [[1.0, 0.3], [0.3, 1.0]],
                    "source": "historical_estimate",
                    "window_end": "2025-01-04T00:00:00Z",
                }
            },
        )


def test_simulators_reject_near_singular_dependence():
    matrix = [[1.0, 1.0 - 1e-12], [1.0 - 1e-12, 1.0]]
    basket = BasketOption(100.0, 30, "call", (0.5, 0.5))
    with pytest.raises(ValueError, match="near-singular"):
        basket.price_mc([100.0, 100.0], 0.02, [0.2, 0.2], matrix, paths=10)
    autocall = Autocallable((100.0, 100.0), (30, 90), 0.01)
    with pytest.raises(ValueError, match="near-singular"):
        autocall.price_mc(
            [100.0, 100.0],
            0.02,
            [0.2, 0.2],
            matrix,
            paths=10,
        )


def test_pnl_endpoint_rejects_live_market_and_cutoff_mismatch():
    market = RiskMarket("A")
    market.mode = "LIVE"
    market.as_of = "2025-01-02"
    trade = Trade("pnl", "equity", "A", quantity=1.0)
    with pytest.raises(ValueError, match="cannot use a LIVE market"):
        PnLEndpoint(
            "open",
            "2025-01-02T00:00:00Z",
            trade,
            PortfolioEngine(markets={"A": market}),
        )

    market.mode = "ARCHIVED"
    with pytest.raises(ValueError, match="does not match.*cutoff"):
        PnLEndpoint(
            "open",
            "2025-01-03T00:00:00Z",
            trade,
            PortfolioEngine(markets={"A": market}),
        )
