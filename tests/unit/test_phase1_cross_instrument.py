import numpy as np
import pandas as pd
import pytest

from derivpricing.instruments.equity.AmericanOption import AmericanOption
from derivpricing.instruments.equity.asian import AsianOption
from derivpricing.instruments.equity.autocallable import Autocallable
from derivpricing.instruments.equity.barrier import BarrierOption
from derivpricing.instruments.equity.basket import BasketOption
from derivpricing.instruments.equity.convertible_bond import ConvertibleBond
from derivpricing.instruments.equity.digital import DigitalOption
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.instruments.equity.lookback import LookbackOption
from derivpricing.instruments.equity.variance_swap import VarianceSwap
from derivpricing.marketdata.snapshot import MarketSnapshot

AS_OF = pd.Timestamp("2030-01-01")


def _market(ticker="AAA", spot=100.0, dividend=1.0):
    rows = []
    for side, strike in (("call", 110.0), ("put", 90.0)):
        rows.append(
            {
                "days": 30,
                "strike": strike,
                "mid": 2.0,
                "bid": 1.9,
                "ask": 2.1,
                "option_type": side,
                "expiry": pd.Timestamp("2030-01-31"),
                "contract_symbol": f"{ticker}-{side}",
                "volume": 10,
                "openInterest": 10,
                "lastTradeDate": AS_OF.tz_localize("UTC"),
            }
        )
    return MarketSnapshot(
        ticker,
        spot=spot,
        option_chain=pd.DataFrame(rows),
        rate_curve={"1M": 0.04, "1Y": 0.04},
        dividend_schedule=[
            {
                "ex_date": "2030-01-16",
                "amount": dividend,
                "kind": "supplied",
            }
        ],
        as_of=AS_OF,
        mode="MANUAL",
    )


def _capture(monkeypatch, owner, method, calls, result=1.0):
    def replacement(self, *args, **kwargs):
        calls.append((args, kwargs))
        return result

    monkeypatch.setattr(owner, method, replacement)


def test_all_ten_instruments_use_snapshot_rate_and_dividend_equivalent(
    monkeypatch,
):
    market = _market()
    other = _market("BBB", 110.0)
    calls = {}
    instruments = {
        "european": EuropeanOption(100, 30, "call"),
        "american": AmericanOption(100, 30, "put"),
        "digital": DigitalOption(100, 30, "call"),
        "asian": AsianOption(100, 30, "call", "geometric"),
        "barrier": BarrierOption(100, 30, "call", 80.0),
        "lookback": LookbackOption(100, 30, "call"),
        "basket": BasketOption(100, 30, "call", (0.5, 0.5), "geometric"),
        "variance": VarianceSwap(0.25, 30, 21),
        "autocall": Autocallable((100.0,), (30,), 0.005, notional=100.0),
        "convertible": ConvertibleBond(100.0, 30, 0.0, 1.0),
    }

    for name in ("european", "american", "digital", "asian", "barrier", "lookback"):
        calls[name] = []
    _capture(monkeypatch, EuropeanOption, "price_bsm", calls["european"])
    _capture(monkeypatch, AmericanOption, "price_binomial", calls["american"])
    _capture(monkeypatch, DigitalOption, "price_bsm", calls["digital"])
    _capture(monkeypatch, AsianOption, "price_geometric", calls["asian"])
    _capture(monkeypatch, BarrierOption, "price_analytic", calls["barrier"])
    _capture(monkeypatch, LookbackOption, "price_analytic", calls["lookback"])

    calls["basket"] = []
    _capture(monkeypatch, BasketOption, "price_geometric", calls["basket"])
    calls["variance_fair"] = []
    _capture(
        monkeypatch,
        VarianceSwap,
        "fair_variance",
        calls["variance_fair"],
        result=0.0625,
    )
    calls["variance_price"] = []
    _capture(monkeypatch, VarianceSwap, "price", calls["variance_price"])
    calls["autocall"] = []
    _capture(monkeypatch, Autocallable, "price_mc", calls["autocall"])
    calls["convertible"] = []
    _capture(monkeypatch, ConvertibleBond, "price_binomial", calls["convertible"])

    results = {
        "european": instruments["european"].price_from_market(
            market=market, vol_model="manual", vol=0.25
        ),
        "american": instruments["american"].price_from_market(
            market=market, vol_model="manual", vol=0.25, steps=20
        ),
        "digital": instruments["digital"].price_from_market(
            market=market, vol_model="manual", vol=0.25
        ),
        "asian": instruments["asian"].price_from_market(
            market=market, vol_model="manual", vol=0.25
        ),
        "barrier": instruments["barrier"].price_from_market(
            market=market, vol_model="manual", vol=0.25
        ),
        "lookback": instruments["lookback"].price_from_market(
            market=market, vol_model="manual", vol=0.25
        ),
        "basket": instruments["basket"].price_from_market(
            markets={"AAA": market, "BBB": other},
            correlation=[[1.0, 0.4], [0.4, 1.0]],
            vol_model="manual",
            vols=(0.25, 0.25),
        ),
        "variance": instruments["variance"].price_from_market(
            market=market, vol_model="manual", vol=0.25
        ),
        "autocall": instruments["autocall"].price_from_market(
            markets={"AAA": market},
            correlation=[[1.0]],
            vol_model="manual",
            vols=(0.25,),
        ),
        "convertible": instruments["convertible"].price_from_market(
            market=market,
            vol_model="manual",
            vol=0.25,
            spread=0.02,
            steps=20,
        ),
    }
    expected_rate = market.get_rate(30)
    expected_q = market.get_dividend_yield(30)
    expected_forward = market.get_forward(30)
    expected_df = market.get_discount_factor(30)
    assert np.exp(-expected_rate * 30 / 365.0) == pytest.approx(expected_df)
    assert market.spot * np.exp((expected_rate - expected_q) * 30 / 365.0) == pytest.approx(
        expected_forward
    )

    for name, args, kwargs in (
        ("european", calls["european"][0][0], calls["european"][0][1]),
        ("american", calls["american"][0][0], calls["american"][0][1]),
        ("digital", calls["digital"][0][0], calls["digital"][0][1]),
        ("asian", calls["asian"][0][0], calls["asian"][0][1]),
        ("barrier", calls["barrier"][0][0], calls["barrier"][0][1]),
        ("lookback", calls["lookback"][0][0], calls["lookback"][0][1]),
        ("convertible", calls["convertible"][0][0], calls["convertible"][0][1]),
    ):
        assert float(args[1]) == pytest.approx(expected_rate), name
        if name == "convertible":
            captured_q = args[4]
        elif "q" in kwargs:
            captured_q = kwargs["q"]
        else:
            captured_q = args[3]
        assert float(captured_q) == pytest.approx(expected_q), name

    assert calls["basket"][0][0][1] == pytest.approx(expected_rate)
    assert np.asarray(calls["basket"][0][0][4])[0] == pytest.approx(expected_q)
    assert calls["variance_fair"][0][0][0] == pytest.approx(expected_rate)
    assert calls["variance_fair"][0][0][2] == pytest.approx(expected_q)
    assert calls["variance_price"][0][0][1] == pytest.approx(expected_rate)
    assert calls["autocall"][0][0][1] == pytest.approx(expected_rate)
    assert np.asarray(calls["autocall"][0][0][4])[0] == pytest.approx(expected_q)
    assert np.asarray(calls["basket"][0][0][4])[1] == pytest.approx(other.get_dividend_yield(30))

    assert expected_forward == pytest.approx(
        (market.spot - market.dividend_curve.pv_dividends(30, market.discount_curve)) / expected_df
    )
    assert expected_q == pytest.approx(
        -np.log(
            (market.spot - market.dividend_curve.pv_dividends(30, market.discount_curve))
            / market.spot
        )
        * 365.0
        / 30
    )
    assert all(value == 1.0 or hasattr(value, "price") for value in results.values())


def test_discrete_american_dividends_replace_equivalent_yield(monkeypatch):
    market = _market(dividend=2.0)
    calls = []

    def pde(self, spot, rate, vol, *args, **kwargs):
        calls.append((spot, rate, vol, kwargs))
        return 7.0

    monkeypatch.setattr(AmericanOption, "price_pde", pde)
    equivalent_q = market.get_dividend_yield(30)
    assert equivalent_q > 0

    result = AmericanOption(100, 30, "call").price_from_market(
        market=market,
        engine="pde",
        vol_model="manual",
        vol=0.25,
        steps=40,
    )

    assert result == 7.0
    assert calls[0][3]["q"] == 0.0
    assert calls[0][3]["dividends"] == [(15.0, 2.0)]
    assert calls[0][3]["dividends"][0][1] * market.get_discount_factor(15) == pytest.approx(
        market.dividend_curve.pv_dividends(30, market.discount_curve)
    )


def test_cash_dividend_foreign_yield_forward_is_single_counted():
    market = _market(dividend=2.0)
    expected_q = market.get_dividend_yield(30)
    pv_dividend = market.dividend_curve.pv_dividends(30, market.discount_curve)
    discrete_forward = (market.spot - pv_dividend) / market.get_discount_factor(30)
    equivalent_forward = market.spot * np.exp((market.get_rate(30) - expected_q) * 30 / 365.0)
    double_counted = (
        (market.spot - pv_dividend)
        * np.exp(-expected_q * 30 / 365.0)
        / market.get_discount_factor(30)
    )

    assert discrete_forward == pytest.approx(equivalent_forward)
    assert market.get_forward(30) == pytest.approx(discrete_forward)
    assert not np.isclose(double_counted, discrete_forward)


def test_american_option_immediately_before_and_after_ex_dividend_matches_quantlib():
    ql = pytest.importorskip("QuantLib")
    before_date = ql.Date(2, 1, 2025)
    ex_date = before_date + 1
    maturity = before_date + 30
    ql.Settings.instance().evaluationDate = before_date
    day_count = ql.Actual365Fixed()
    calendar = ql.NullCalendar()
    spot_before = 110.0
    dividend = 2.0
    rate, vol, strike = 0.03, 0.25, 100.0

    def process(evaluation_date, spot):
        risk_free = ql.FlatForward(evaluation_date, rate, day_count)
        yield_curve = ql.FlatForward(evaluation_date, 0.0, day_count)
        black_vol = ql.BlackConstantVol(evaluation_date, calendar, vol, day_count)
        return ql.BlackScholesMertonProcess(
            ql.QuoteHandle(ql.SimpleQuote(spot)),
            ql.YieldTermStructureHandle(yield_curve),
            ql.YieldTermStructureHandle(risk_free),
            ql.BlackVolTermStructureHandle(black_vol),
        )

    before_option = ql.VanillaOption(
        ql.PlainVanillaPayoff(ql.Option.Call, strike),
        ql.AmericanExercise(before_date, maturity),
    )
    before_option.setPricingEngine(
        ql.FdBlackScholesVanillaEngine(
            process(before_date, spot_before),
            [ql.FixedDividend(dividend, ex_date)],
            300,
            300,
        )
    )
    quantlib_before = before_option.NPV()
    model_before = AmericanOption(strike, 30, "call").price_pde(
        spot_before,
        rate,
        vol,
        space_steps=500,
        time_steps=400,
        q=0.0,
        dividends=((1.0, dividend),),
    )

    ql.Settings.instance().evaluationDate = ex_date
    after_option = ql.VanillaOption(
        ql.PlainVanillaPayoff(ql.Option.Call, strike),
        ql.AmericanExercise(ex_date, maturity),
    )
    after_option.setPricingEngine(
        ql.FdBlackScholesVanillaEngine(
            process(ex_date, spot_before - dividend),
            [],
            300,
            300,
        )
    )
    quantlib_after = after_option.NPV()
    model_after = AmericanOption(strike, 29, "call").price_pde(
        spot_before - dividend,
        rate,
        vol,
        space_steps=500,
        time_steps=400,
        q=0.0,
    )

    assert model_before == pytest.approx(quantlib_before, abs=0.002)
    assert model_after == pytest.approx(quantlib_after, abs=0.002)
    assert model_after - model_before == pytest.approx(quantlib_after - quantlib_before, abs=0.002)
    assert model_before > model_after
