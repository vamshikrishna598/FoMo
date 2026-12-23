
import numpy as np
import pytest

from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade
from derivpricing.risk import (
    HedgeLedger,
    MarketScenario,
    expected_shortfall,
    finite_difference,
    historical_portfolio_losses,
    normal_expected_shortfall,
    normal_var,
    optimize_hedge,
    portfolio_greeks,
    run_scenario,
    simulate_gbm_hedging,
    value_at_risk,
)


class MockMarket:
    def __init__(self, ticker, spot, rate=0.02, dividend_yield=0.01):
        self.ticker = ticker
        self.spot = spot
        self.rate = rate
        self.dividend_yield = dividend_yield
        self.data_sources = {"spot": "test"}
        self.resolved_market_inputs = {}

    def get_rate(self, days):
        return self.rate

    def get_rate_with_source(self, days):
        return self.rate, "test"

    def get_dividend_yield(self, days):
        return self.dividend_yield

    def get_dividend_yield_with_source(self, days):
        return self.dividend_yield, "test"

    def get_iv(self, *args, **kwargs):
        return 0.2


def stock(quantity=2.0):
    return Portfolio(
        portfolio_id="risk",
        trades=[Trade("stock", "equity", "ABC", quantity=quantity)],
    )


def engine():
    return PortfolioEngine(markets={"ABC": MockMarket("ABC", 100)})


def test_stock_scenario_is_full_revaluation_and_linear():
    portfolio = stock()
    result = run_scenario(
        portfolio,
        engine(),
        MarketScenario(name="up-ten", spot={"ABC": 0.10}),
    )

    assert result.base_value == pytest.approx(200)
    assert result.shocked_value == pytest.approx(220)
    assert result.pnl == pytest.approx(20)


def test_zero_shock_has_zero_pnl_and_consistent_value():
    result = run_scenario(stock(), engine(), MarketScenario(name="zero"))
    assert result.shocked_value == pytest.approx(result.base_value)
    assert result.pnl == pytest.approx(0)


def test_normal_var_benchmark_and_expected_shortfall():
    mu = 1.25
    sigma = 3.5
    alpha = 0.975
    rng = np.random.default_rng(7)
    samples = rng.normal(mu, sigma, 500_000)

    assert value_at_risk(samples, alpha) == pytest.approx(
        normal_var(mu, sigma, alpha), abs=0.02
    )
    assert expected_shortfall(samples, alpha) == pytest.approx(
        normal_expected_shortfall(mu, sigma, alpha), abs=0.03
    )


def test_optimizer_neutralizes_two_risk_factors():
    sensitivities = np.array([[2.0, 1.0], [0.5, 3.0]])
    exposure = np.array([7.0, -4.0])
    result = optimize_hedge(sensitivities, exposure)

    assert result.success
    assert exposure + sensitivities @ result.quantities == pytest.approx(
        np.zeros(2), abs=1e-7
    )


def test_hedging_ledger_reconciles_cash_and_trade_flows():
    ledger = HedgeLedger("ABC", cash=100.0, transaction_cost_bps=10)
    trade = ledger.trade(2.0, 20.0)

    assert trade.cash_flow == pytest.approx(-40.04)
    assert ledger.cash == pytest.approx(59.96)
    assert ledger.value(20.0) == pytest.approx(99.96)
    assert ledger.transactions[0].cash_balance == pytest.approx(ledger.cash)


def test_dynamic_gbm_hedge_accounting_uses_target_cash_and_costs():
    result = simulate_gbm_hedging(
        initial_spot=100,
        rate=0.0,
        volatility=0.0,
        target_value=lambda spot, elapsed: spot,
        target_delta=lambda spot, remaining: 1.0,
        horizon_years=1,
        paths=1,
        steps=2,
        transaction_cost_bps=10,
        seed=3,
    )

    assert result.terminal_pnl == pytest.approx([-0.1])
    assert result.transaction_costs == pytest.approx([0.1])
    ledger = result.ledgers[0]
    assert ledger.hedge_quantity == pytest.approx(-1)
    assert ledger.value(100, 100) == pytest.approx(result.terminal_pnl[0])


def test_scalar_finite_difference_handles_higher_order():
    assert finite_difference(lambda x: x**4 + 2 * x, 3.0, 1e-3) == pytest.approx(
        4 * 3**3 + 2, rel=1e-8
    )
    assert finite_difference(
        lambda x: x**4 + 2 * x, 3.0, 5e-3, order=2
    ) == pytest.approx(12 * 3**2, rel=1e-6)
    assert finite_difference(
        lambda x: x**3, 2.0, 1e-3, order=3
    ) == pytest.approx(6, rel=1e-6)


def test_portfolio_greeks_stock_delta_gamma_and_vega():
    greeks = portfolio_greeks(stock(3), engine())

    assert greeks["delta"] == pytest.approx(3, rel=1e-10)
    assert greeks["gamma"] == pytest.approx(0, abs=1e-8)
    assert greeks["vega"] == pytest.approx(0, abs=1e-8)


def test_portfolio_greeks_use_one_sided_dividend_bump_at_zero():
    portfolio = Portfolio(trades=[
        Trade(
            "risk-zero-q",
            "european",
            "ABC",
            terms={"strike": 100.0, "days": 30, "option_type": "call"},
            pricing={"engine": "bsm", "vol_model": "manual", "vol": 0.2},
        )
    ])
    risk_engine = PortfolioEngine(
        markets={"ABC": MockMarket("ABC", 100, dividend_yield=0.0)}
    )

    greeks = portfolio_greeks(portfolio, risk_engine, higher_order=False)

    assert np.isfinite(greeks["dividend_delta"])
    assert greeks["dividend_delta"] < 0


def test_scenarios_shock_explicit_pricing_market_overrides():
    from derivpricing.instruments.equity.EuropeanOption import EuropeanOption

    trade = Trade(
        "risk-explicit-market",
        "european",
        "ABC",
        terms={"strike": 100.0, "days": 30, "option_type": "call"},
        pricing={
            "engine": "bsm",
            "vol_model": "manual",
            "vol": 0.2,
            "rate": 0.03,
            "dividend_yield": 0.01,
        },
    )
    result = run_scenario(
        trade,
        PortfolioEngine(markets={"ABC": MockMarket("ABC", 100)}),
        MarketScenario(name="explicit-rate-bump", rate=0.01),
    )
    expected = EuropeanOption(100.0, 30, "call").price_bsm(
        100.0, 0.04, 0.2, q=0.01
    ) * 100.0

    assert result.shocked_value == pytest.approx(expected, rel=1e-12)
    assert result.shocked_value != pytest.approx(result.base_value)


def test_scalar_scenario_trade_fast_path_is_dataclass_equivalent():
    from derivpricing.risk.scenarios import _shock_trade

    trade = Trade(
        "risk-scalar-fast-path",
        "european",
        "ABC",
        quantity=3,
        terms={"strike": 100.0, "days": 30, "option_type": "call"},
        pricing={
            "engine": "bsm",
            "vol_model": "manual",
            "spot": 100.0,
            "vol": 0.2,
            "rate": 0.03,
            "dividend_yield": 0.01,
        },
    )
    scenario = MarketScenario(
        name="scalar-fast-path",
        spot={"ABC": 0.05},
        vol={"ABC": 0.02},
        rate=0.001,
        dividend_yield=0.002,
    )

    shocked = _shock_trade(trade, scenario)

    assert shocked == trade.amend(
        pricing={
            **trade.pricing,
            "spot": 105.0,
            "vol": 0.22,
            "rate": 0.031,
            "dividend_yield": 0.012,
        }
    )
    assert shocked is not trade
    assert trade.pricing["spot"] == 100.0


def test_historical_portfolio_losses_use_portfolio_ticker_names():
    losses = historical_portfolio_losses(stock(), engine(), [0.10, -0.05])

    assert losses == pytest.approx([-20.0, 10.0])
