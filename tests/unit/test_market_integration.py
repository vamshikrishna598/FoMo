import math

import numpy as np
import pandas as pd
import pytest
import yfinance as yf

from derivpricing.analytics.implied_vol import HestonModel
from derivpricing.instruments.equity.AmericanOption import AmericanOption
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.marketdata.quotes import YahooFinanceQuotes
from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.models.black_scholes import BlackScholesModel


def frozen_market():
    chain = pd.DataFrame([
        {
            "days": 30,
            "strike": 265.0,
            "mid": 9.22,
            "option_type": "call",
            "expiry": pd.Timestamp("2027-01-19"),
        },
        {
            "days": 30,
            "strike": 265.0,
            "mid": 8.90,
            "option_type": "put",
            "expiry": pd.Timestamp("2027-01-19"),
        },
    ])
    return MarketSnapshot(
        "TEST",
        spot=264.38,
        option_chain=chain,
        rate_curve={"1M": 0.0431, "1Y": 0.0431},
        dividend_yield=0.0,
    )


def test_asian_module_import_and_market_adapter():
    from derivpricing.instruments.equity.asian import AsianOption

    market = frozen_market()
    asian = AsianOption(strike=265.0, days=30, option_type="call", average="geometric")

    assert AsianOption is not None
    assert asian.price_from_market(
        market=market,
        vol_model="manual",
        vol=0.30,
    ) > 0


def test_mapping_multi_asset_and_convertible_coverage():
    from derivpricing.instruments.equity.basket import BasketOption
    from derivpricing.instruments.equity.convertible_bond import ConvertibleBond

    market_amzn = frozen_market()
    market_msft = MarketSnapshot(
        "MSFT",
        spot=452.15,
        option_chain=market_amzn.option_chain,
        rate_curve={"1M": 0.0431, "1Y": 0.0431},
        dividend_yield=0.0,
    )

    basket = BasketOption(
        strike=358.0,
        days=30,
        option_type="call",
        weights=(0.5, 0.5),
    )
    value = basket.price_from_market(
        markets={"AMZN": market_amzn, "MSFT": market_msft},
        correlation=[[1.0, 0.0], [0.0, 1.0]],
        vol_model="manual",
        vols=(0.30, 0.25),
        paths=1000,
        seed=42,
    )
    assert value > 0

    bond = ConvertibleBond(
        face=1000,
        days=1095,
        coupon_rate=0.04,
        conversion_ratio=10,
        frequency=2,
        calls={730: 1050},
        puts={365: 980},
    )
    if hasattr(market_amzn.vol_engine, "svi_params"):
        with pytest.raises(ValueError, match="supported SVI|SVI maturity coverage|convertible"):
            bond.price_from_market(
                market=market_amzn,
                vol_model="svi",
                spread=0.0,
            )


def test_historical_correlation(monkeypatch):
    import yfinance as yf

    index = pd.date_range("2025-01-01", periods=20, freq="B")
    closes = pd.DataFrame(
        {
            "AMZN": 200 * (1.001 ** pd.Series(range(20))).to_numpy(),
            "MSFT": 300 * (1.002 ** pd.Series(range(20))).to_numpy(),
        },
        index=index,
    )
    frame = pd.concat({"Close": closes}, axis=1)

    monkeypatch.setattr(yf, "download", lambda *args, **kwargs: frame)

    from derivpricing.instruments.equity.market_adapter import (
        estimate_historical_correlation,
    )

    correlation = estimate_historical_correlation(["AMZN", "MSFT"], lookback=18)

    assert correlation.shape == (2, 2)
    assert abs(correlation[0, 0] - 1.0) < 1e-12
    assert abs(correlation[1, 1] - 1.0) < 1e-12


def test_european_manual_benchmarks():
    call = EuropeanOption(strike=265.0, days=30, option_type="call")
    put = EuropeanOption(strike=265.0, days=30, option_type="put")

    assert call.price_bsm(264.38, 0.0431, 0.30) == pytest.approx(9.222590, abs=1e-6)
    assert put.price_bsm(264.38, 0.0431, 0.30) == pytest.approx(8.905498, abs=1e-6)


def test_snapshot_manual_european_bsm():
    market = frozen_market()
    call = EuropeanOption(strike=265.0, days=30, option_type="call")

    value = call.price(market=market, engine="bsm", vol_model="manual", vol=0.30)

    assert value == pytest.approx(9.222590, abs=1e-6)


def test_market_adapter_allows_zero_volatility_and_signed_carry():
    market = frozen_market()
    call = EuropeanOption(strike=100.0, days=30, option_type="call")

    deterministic = call.price_bsm(100.0, 0.0, 0.0, q=-0.01)
    adapted = call.price_from_market(
        market=market,
        vol_model="manual",
        vol=0.0,
        spot=100.0,
        rate=0.0,
        dividend_yield=-0.01,
    )

    assert adapted == pytest.approx(deterministic)


def test_snapshot_caching_and_units():
    market = frozen_market()

    assert market.get_rate(30) == pytest.approx(0.0431)
    assert market.get_dividend_yield(30) == 0.0
    assert market.get_forward(30) == pytest.approx(
        264.38 * math.exp(0.0431 * 30 / 365),
        abs=1e-8,
    )


def test_all_equity_package_exports_import():
    from derivpricing.instruments.equity import (
        AmericanOption,
        AsianOption,
        Autocallable,
        BarrierOption,
        BasketOption,
        ConvertibleBond,
        DigitalOption,
        EuropeanOption,
        LookbackOption,
        VarianceSwap,
    )

    assert all([
        AmericanOption,
        AsianOption,
        Autocallable,
        BarrierOption,
        BasketOption,
        ConvertibleBond,
        DigitalOption,
        EuropeanOption,
        LookbackOption,
        VarianceSwap,
    ])


def test_additional_manual_market_adapters():
    market = frozen_market()

    from derivpricing.instruments.equity.asian import AsianOption
    from derivpricing.instruments.equity.digital import DigitalOption

    digital = DigitalOption(strike=265.0, days=30, option_type="call", payout=1.0)
    asian = AsianOption(strike=265.0, days=30, option_type="call", average="geometric")

    digital_value = digital.price_from_market(
        market=market, engine="bsm", vol_model="manual", vol=0.30
    )
    assert 0 < digital_value < 1
    assert asian.price_from_market(
        market=market, vol_model="manual", vol=0.30
    ) > 0


def test_european_market_greeks_and_refresh():
    market = frozen_market()
    call = EuropeanOption(strike=265.0, days=30, option_type="call")

    greeks = call.greeks_from_market(
        market=market,
        vol_model="manual",
        vol=0.30,
    )

    assert greeks["delta"] > 0
    assert greeks["gamma"] > 0

    old_timestamp = market.quote_timestamps["spot"]
    market.refresh()
    assert market.quote_timestamps["spot"] >= old_timestamp
    assert market.spot == 264.38


def test_correlation_validation_and_variance_coverage():
    from derivpricing.instruments.equity.market_adapter import validate_correlation
    from derivpricing.instruments.equity.variance_swap import VarianceSwap

    assert validate_correlation([[1.0, 0.5], [0.5, 1.0]]).shape == (2, 2)

    for invalid in (
        [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        [[1.0, 1.2], [1.2, 1.0]],
        [[1.0, 0.8], [0.7, 1.0]],
    ):
        with pytest.raises(ValueError):
            validate_correlation(invalid)

    market = frozen_market()
    swap = VarianceSwap(strike_vol=0.30, days=30, observations=21)
    report = swap.variance_strip_report(market=market)

    assert report["coverage"] == "limited"
    assert report["strikes"] == [265.0]


def test_american_market_greeks():
    market = frozen_market()
    put = AmericanOption(strike=265.0, days=30, option_type="put")

    greeks = put.greeks_from_market(
        market=market,
        vol_model="manual",
        vol=0.30,
        steps=100,
    )

    assert greeks["delta"] < 0
    assert greeks["gamma"] > 0


def test_american_manual_benchmarks():
    call = AmericanOption(strike=265.0, days=30, option_type="call")
    put = AmericanOption(strike=265.0, days=30, option_type="put")

    assert call.price_binomial(264.38, 0.0431, 0.30) == pytest.approx(9.224760, abs=1e-6)
    assert put.price_binomial(264.38, 0.0431, 0.30) == pytest.approx(8.972874, abs=1e-6)


def dividend_chain(spot, rate, dividend_yield, volatility=0.20):
    rows = []
    for days in (30, 90):
        time = days / 365
        forward = spot * math.exp((rate - dividend_yield) * time)
        for moneyness in (0.80, 0.90, 1.00, 1.10, 1.20):
            strike = forward * moneyness
            option_type = "put" if strike < forward else "call"
            model = BlackScholesModel(
                spot,
                strike,
                rate,
                volatility,
                time,
                dividend_yield=dividend_yield,
            )
            mid = model.BSM_put() if option_type == "put" else model.BSM_call()
            rows.append(
                {
                    "days": days,
                    "strike": strike,
                    "mid": mid,
                    "option_type": option_type,
                    "expiry": pd.Timestamp("2030-01-01"),
                }
            )
    return pd.DataFrame(rows)


def test_snapshot_automatically_resolves_dividend_yield(monkeypatch):
    monkeypatch.setattr(
        YahooFinanceQuotes,
        "get_dividend_yield",
        staticmethod(lambda ticker: 0.018),
    )
    market = MarketSnapshot(
        "TEST",
        spot=100.0,
        option_chain=dividend_chain(100.0, 0.03, 0.018),
        rate_curve={"1M": 0.03, "1Y": 0.03},
    )

    assert market.dividend_yield == pytest.approx(0.018)
    assert market.vol_engine.dividend_yield == pytest.approx(0.018)
    assert market.data_sources["dividend_yield"] == "Yahoo Finance"


def test_yahoo_dividend_yield_units_are_normalized(monkeypatch):
    class Ticker:
        info = {
            "dividendYield": 0.89,
            "trailingAnnualDividendRate": 3.71,
            "currentPrice": 459.0,
        }

    monkeypatch.setattr(yf, "Ticker", lambda ticker: Ticker())
    assert YahooFinanceQuotes.get_dividend_yield("MSFT") == pytest.approx(
        3.71 / 459.0
    )
    Ticker.info = {"dividendYield": 0.89, "currentPrice": 459.0}
    assert YahooFinanceQuotes.get_dividend_yield("MSFT") == pytest.approx(.0089)


def test_missing_dividend_data_requires_explicit_override(monkeypatch):
    def unavailable(ticker):
        raise ValueError(
            "Dividend yield is unavailable; pass 0.0 when zero is confirmed."
        )

    monkeypatch.setattr(
        YahooFinanceQuotes, "get_dividend_yield", staticmethod(unavailable)
    )
    arguments = dict(
        spot=100.0,
        option_chain=dividend_chain(100.0, 0.03, 0.0),
        rate_curve={"1M": 0.03, "1Y": 0.03},
    )
    with pytest.raises(ValueError, match="Dividend yield is unavailable"):
        MarketSnapshot("TEST", **arguments)

    market = MarketSnapshot("TEST", dividend_yield=0.0, **arguments)
    assert market.get_dividend_yield(30) == 0.0
    assert market.data_sources["dividend_yield"] == "manual_override"


def test_snapshot_calibration_uses_resolved_rate_and_nonzero_dividend():
    spot, rate, dividend_yield, volatility = 100.0, 0.03, 0.018, 0.20
    market = MarketSnapshot(
        "TEST",
        spot=spot,
        option_chain=dividend_chain(spot, rate, dividend_yield, volatility),
        rate_curve={"1M": rate, "1Y": rate},
        dividend_yield=dividend_yield,
    )

    expected_forward = spot * math.exp((rate - dividend_yield) * 30 / 365)
    assert market.vols_df.query("days == 30")["forward"].iloc[0] == pytest.approx(
        expected_forward
    )
    assert market.vols_df["iv_mid"].to_numpy() == pytest.approx(
        np.full(len(market.vols_df), volatility), abs=1e-8
    )
    calibrated = market.calibrate_svi()
    assert set(calibrated["days"]) == {30, 90}
    assert market.get_iv(expected_forward, 30, model="svi") == pytest.approx(
        volatility, abs=1e-6
    )


def test_nonzero_dividends_are_consistent_in_pricing_and_greeks():
    spot, rate, dividend_yield, volatility = 100.0, 0.03, 0.02, 0.25
    market = MarketSnapshot(
        "TEST",
        spot=spot,
        option_chain=dividend_chain(spot, rate, dividend_yield, volatility),
        rate_curve={"1M": rate, "1Y": rate},
        dividend_yield=dividend_yield,
    )
    european = EuropeanOption(strike=100.0, days=30, option_type="call")
    american = AmericanOption(strike=100.0, days=30, option_type="put")

    european_price = european.price_from_market(
        market=market, vol_model="manual", vol=volatility
    )
    expected_european = european.price_bsm(spot, rate, volatility, dividend_yield)
    assert european_price == pytest.approx(expected_european)
    expected_greeks = european.greeks(spot, rate, volatility, dividend_yield)
    assert european.greeks_from_market(
        market=market, vol_model="manual", vol=volatility
    ) == pytest.approx(expected_greeks)

    american_price = american.price_from_market(
        market=market, vol_model="manual", vol=volatility, engine="binomial"
    )
    assert american_price == pytest.approx(
        american.price_binomial(spot, rate, volatility, 1000, dividend_yield)
    )
    expected_american = american.greeks(
        spot, rate, volatility, dividend_yield
    )
    assert american.greeks_from_market(
        market=market, vol_model="manual", vol=volatility
    ) == pytest.approx(expected_american)


def test_heston_uses_snapshot_rate_and_dividend_without_global_fetch(monkeypatch):
    spot, rate, dividend_yield = 100.0, 0.03, 0.018
    market = MarketSnapshot(
        "TEST",
        spot=spot,
        option_chain=dividend_chain(spot, rate, dividend_yield),
        rate_curve={"1M": rate, "1Y": rate},
        dividend_yield=dividend_yield,
    )
    params = {
        "v0": 0.04,
        "kappa": 2.0,
        "theta": 0.04,
        "xi": 0.30,
        "rho": -0.5,
    }

    def no_global_rate_fetch(days):
        raise AssertionError("snapshot Heston path fetched an independent rate")

    monkeypatch.setattr(
        "derivpricing.analytics.interpol_r.interpolate_rates",
        no_global_rate_fetch,
    )
    strike = market.get_forward(30)
    iv = market.vol_engine.get_heston_iv(30, strike, params=params)
    reference_price = HestonModel(**params).call(
        spot, strike, 30, rate, dividend_yield
    )
    reference_iv = market.vol_engine.implied_volatility(
        spot,
        strike,
        30 / 365,
        "call",
        reference_price,
        rate=rate,
        dividend_yield=dividend_yield,
    )

    assert iv == pytest.approx(reference_iv)


def test_market_overrides_accept_explicit_zero_values_and_expose_sources():
    market = frozen_market()
    option = EuropeanOption(strike=market.spot, days=30, option_type="call")

    option.price_from_market(
        market=market,
        vol_model="manual",
        vol=0.30,
        spot=0.0 + market.spot,
        rate=0.0,
        dividend_yield=0.0,
    )

    inputs = market.get_resolved_market_inputs()
    assert inputs["rate"] == {"value": 0.0, "source": "manual_override"}
    assert inputs["dividend_yield"] == {
        "value": 0.0,
        "source": "manual_override",
    }
    assert inputs["volatility"]["source"] == "manual_override"


def test_basket_and_autocallable_estimate_correlation_when_omitted(monkeypatch):
    from derivpricing.instruments.equity.autocallable import Autocallable
    from derivpricing.instruments.equity.basket import BasketOption

    first, second = frozen_market(), frozen_market()
    second.ticker = "SECOND"
    observed = []

    def estimate(other_markets):
        observed.append(tuple(market.ticker for market in other_markets))
        return np.array([[1.0, 0.35], [0.35, 1.0]])

    monkeypatch.setattr(first, "estimate_historical_correlation", estimate)
    first_spot = first.spot
    BasketOption(
        strike=first.spot,
        days=30,
        option_type="call",
        weights=(0.5, 0.5),
    ).price_from_market(
        [first, second],
        vol_model="manual",
        vols=(0.20, 0.25),
        spot=(first_spot + 1.0, 270.0),
        paths=500,
    )

    assert observed
    assert first.resolved_market_inputs["correlation"]["source"] == (
        "historical_market"
    )
    note = Autocallable(
        initial_spots=(first_spot, second.spot),
        observation_days=(30,),
        coupon=0.01,
    )
    note.price_from_market(
        [first, second],
        vol_model="manual",
        vols=(0.20, 0.25),
        spot=(first_spot + 2.0, second.spot + 3.0),
        paths=500,
    )
    assert note.initial_spots == (first_spot, second.spot)


def test_multi_asset_market_inputs_require_common_discount_rate():
    from derivpricing.instruments.equity.basket import BasketOption

    first = frozen_market()
    second = MarketSnapshot(
        "SECOND",
        spot=101.0,
        option_chain=first.option_chain,
        rate_curve={"1M": 0.02, "1Y": 0.02},
        dividend_yield=0.0,
    )
    basket = BasketOption(
        strike=100.0,
        days=30,
        option_type="call",
        weights=(0.5, 0.5),
    )

    with pytest.raises(ValueError, match="common rate"):
        basket.price_from_market(
            [first, second],
            correlation=np.eye(2),
            vol_model="manual",
            vols=(0.20, 0.25),
        )
    assert basket.price_from_market(
        [first, second],
        correlation=np.eye(2),
        vol_model="manual",
        vols=(0.20, 0.25),
        rate=0.0,
        paths=500,
    ) > 0


def test_convertible_requires_explicit_credit_spread():
    from derivpricing.instruments.equity.convertible_bond import ConvertibleBond

    bond = ConvertibleBond(
        face=1000,
        days=30,
        coupon_rate=0.0,
        conversion_ratio=5,
    )
    with pytest.raises(ValueError, match="credit spread is required"):
        bond.price_from_market(
            market=frozen_market(), vol_model="manual", vol=0.30
        )
    assert bond.price_from_market(
        market=frozen_market(),
        vol_model="manual",
        vol=0.30,
        spread=0.0,
    ) > 0


def test_variance_swap_market_greeks_and_resolved_sources():
    from derivpricing.instruments.equity.variance_swap import VarianceSwap

    market = frozen_market()
    swap = VarianceSwap(strike_vol=0.30, days=30, observations=21)
    greeks = swap.greeks_from_market(
        market=market,
        vol_model="manual",
        vol=0.30,
        rate=0.0,
        dividend_yield=0.0,
    )

    assert greeks["delta"] == greeks["gamma"] == 0.0
    assert np.isfinite(greeks["vega"])
    assert np.isfinite(greeks["rho"])
    assert market.resolved_market_inputs["rate"]["source"] == "manual_override"
