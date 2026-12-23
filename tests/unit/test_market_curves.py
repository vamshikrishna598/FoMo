from math import exp, log

import numpy as np
import pandas as pd
import pytest

from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.marketdata.quotes import YahooFinanceQuotes
from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.termstructures.discount_curve import DiscountCurve
from derivpricing.termstructures.dividend_curve import DividendCurve


def reference_df(rate, days):
    return exp(-rate * days / 365.0)


def test_flat_zero_rate_and_zero_rate_curve():
    curve = DiscountCurve.from_zero_rates({"1M": 0.0, "1Y": 0.0})
    assert curve.discount_factor(0) == 1.0
    assert curve.discount_factor(123) == pytest.approx(1.0)
    assert curve.zero_rate(123) == pytest.approx(0.0, abs=1e-14)


def test_yahoo_retains_valid_bids_when_last_trade_is_older(monkeypatch):
    from types import SimpleNamespace

    def option_row(strike, bid, ask, symbol, traded):
        return {
            "contractSymbol": symbol,
            "strike": strike,
            "bid": bid,
            "ask": ask,
            "contractSize": "REGULAR",
            "currency": "USD",
            "inTheMoney": False,
            "volume": 0,
            "openInterest": 0,
            "lastTradeDate": pd.Timestamp(traded),
        }

    calls = pd.DataFrame(
        [
            option_row(100, 3.0, 3.2, "TEST260130C00100000", "2025-12-29"),
            option_row(105, 0.0, 0.0, "TEST260130C00105000", "2025-12-31"),
        ]
    )

    class Vendor:
        options = ["2026-01-30"]

        def option_chain(self, expiry):
            return SimpleNamespace(calls=calls, puts=pd.DataFrame())

    monkeypatch.setattr("derivpricing.marketdata.quotes.yf.Ticker", lambda symbol: Vendor())
    monkeypatch.setattr("derivpricing.marketdata.quotes.time.sleep", lambda value: None)

    chain = YahooFinanceQuotes.get_full_options_chain("TEST", as_of="2025-12-31")

    assert len(chain) == 1
    assert chain.iloc[0]["contract_symbol"] == "TEST260130C00100000"
    assert chain.iloc[0]["lastTradeDate"] == pd.Timestamp("2025-12-29")
    assert len(chain.attrs["raw_option_chain"]) == 2
    pd.testing.assert_frame_equal(
        chain,
        chain.attrs["clean_option_chain"],
        check_names=False,
    )


def test_negative_rate_does_not_force_decreasing_factors():
    curve = DiscountCurve.from_flat_zero_rate(-0.02)
    assert curve.discount_factor(365) > curve.discount_factor(0)
    assert curve.zero_rate(90) == pytest.approx(-0.02)


@pytest.mark.parametrize(
    "quotes",
    [
        {"6M": 0.035, "1Y": 0.038, "2Y": 0.041},
        {"6M": 0.050, "1Y": 0.045, "2Y": 0.040, "3Y": 0.038},
    ],
)
def test_treasury_par_bootstrap_reprices_synthetic_instruments(quotes):
    curve = DiscountCurve.from_treasury_par_yields(quotes)
    assert max(abs(value) for value in curve.repricing_residuals.values()) < 1e-8
    assert all(factor > 0 for factor in curve.discount_factors)
    assert "not an OIS curve" in curve.warnings[0]


def test_discount_factor_log_interpolation_and_forward_consistency():
    curve = DiscountCurve.from_zero_rates({"1M": 0.02, "1Y": 0.04})
    middle = 183.0
    expected = exp(
        np.interp(
            middle,
            curve.days,
            np.log(curve.discount_factors),
        )
    )
    assert curve.discount_factor(middle) == pytest.approx(expected)
    assert curve.forward_rate(30, middle) == pytest.approx(
        log(curve.discount_factor(30) / curve.discount_factor(middle))
        * 365.0
        / (middle - 30)
    )


def test_short_nonstandard_maturity_and_extrapolation_policy():
    curve = DiscountCurve.from_zero_rates({"1M": 0.04, "1Y": 0.045})
    assert curve.discount_factor(7) > 0
    assert curve.diagnostics()["curve"][0]["days"] == 0
    strict = DiscountCurve(
        curve.days,
        curve.discount_factors,
        labels=curve.labels,
        extrapolation_policy="error",
    )
    with pytest.raises(ValueError, match="after curve support"):
        strict.discount_factor(800)


def test_dividend_free_stock_and_explicit_zero():
    curve = DiscountCurve.from_zero_rates({"1M": 0.03, "1Y": 0.03})
    dividends = DividendCurve.from_zero("2025-01-01")
    assert dividends.pv_dividends(365, curve) == 0.0
    assert dividends.dividend_yield(100, 365, curve) == 0.0
    assert dividends.forward_price(100, 365, curve) == pytest.approx(
        100 / curve.discount_factor(365)
    )


def test_single_and_multiple_dividend_forward_and_equivalent_yield():
    origin = pd.Timestamp("2025-01-01")
    curve = DiscountCurve.from_zero_rates({"1M": 0.03, "1Y": 0.03})
    dividends = DividendCurve.from_schedule(
        origin,
        [
            {"ex_date": "2025-04-01", "amount": 0.8, "kind": "announced"},
            {"ex_date": "2025-07-01", "amount": 0.9, "kind": "projected"},
        ],
    )
    pv = sum(
        item["amount"]
        * curve.discount_factor((pd.Timestamp(item["ex_date"]) - origin).days)
        for item in dividends.get_dividend_schedule()
    )
    assert dividends.pv_dividends(250, curve) == pytest.approx(pv)
    equivalent = dividends.dividend_yield(100, 250, curve)
    forward = dividends.forward_price(100, 250, curve)
    assert forward == pytest.approx(100 * exp((curve.zero_rate(250) - equivalent) * 250 / 365))


def test_invalid_and_unavailable_dividend_schedules_are_rejected():
    with pytest.raises(ValueError):
        DividendCurve.from_schedule(
            "2025-01-01",
            [{"ex_date": "2025-02-01", "amount": -1}],
        )
    with pytest.raises(ValueError, match="unavailable"):
        DividendCurve("2025-01-01")


def test_flat_curve_matches_quantlib_matching_convention():
    ql = pytest.importorskip("QuantLib")
    rate = 0.037
    curve = DiscountCurve.from_flat_zero_rate(rate)
    ql.Settings.instance().evaluationDate = ql.Date(1, 1, 2025)
    term = ql.FlatForward(
        ql.Date(1, 1, 2025),
        ql.QuoteHandle(ql.SimpleQuote(rate)),
        ql.Actual365Fixed(),
        ql.Continuous,
        ql.Annual,
    )
    for days in (1, 30, 183, 365):
        expected = term.discount(ql.Date(1, 1, 2025) + int(days))
        assert curve.discount_factor(days) == pytest.approx(expected, abs=2e-14)


@pytest.mark.parametrize(
    "quotes",
    [
        {"6M": 0.035, "1Y": 0.038, "2Y": 0.041},
        {"6M": 0.050, "1Y": 0.045, "2Y": 0.040, "3Y": 0.038},
    ],
)
def test_nonflat_treasury_bootstrap_matches_quantlib(quotes):
    ql = pytest.importorskip("QuantLib")
    today = ql.Date(2, 1, 2025)
    ql.Settings.instance().evaluationDate = today
    calendar = ql.NullCalendar()
    day_count = ql.Actual365Fixed()
    convention = ql.Unadjusted
    helpers = []
    for label, rate in quotes.items():
        tenor = int(label[:-1])
        unit = ql.Months if label.endswith("M") else ql.Years
        period = ql.Period(tenor, unit)
        if label == "6M":
            helpers.append(
                ql.DepositRateHelper(
                    float(rate),
                    period,
                    0,
                    calendar,
                    convention,
                    False,
                    day_count,
                )
            )
            continue
        maturity = calendar.advance(today, period)
        schedule = ql.Schedule(
            today,
            maturity,
            ql.Period(6, ql.Months),
            calendar,
            convention,
            convention,
            ql.DateGeneration.Forward,
            False,
        )
        helpers.append(
            ql.FixedRateBondHelper(
                ql.QuoteHandle(ql.SimpleQuote(100.0)),
                0,
                100.0,
                schedule,
                [float(rate)],
                ql.Thirty360(ql.Thirty360.BondBasis),
            )
        )
    term = ql.PiecewiseLogLinearDiscount(
        today, helpers, day_count
    )
    curve = DiscountCurve.from_treasury_par_yields(
        quotes,
        valuation_date="2025-01-02",
        instrument_convention=(
            "ACT/365; simple 6M deposit; semiannual par bonds"
        ),
    )
    for pillar_day, label, factor in zip(
        curve.days, curve.labels, curve.discount_factors
    ):
        pillar = calendar.advance(
            today,
            int(label[:-1]),
            ql.Months if label.endswith("M") else ql.Years,
        )
        assert (pillar - today) == int(pillar_day)
        assert factor == pytest.approx(term.discount(pillar), abs=2e-11), label


def _option_chain():
    rows = []
    for side, strike in (("call", 105.0), ("put", 95.0)):
        mid = EuropeanOption(strike, 30, side).price_bsm(100, 0.04, 0.25, 0.0)
        rows.append(
            {
                "days": 30,
                "strike": strike,
                "mid": mid,
                "bid": mid * 0.99,
                "ask": mid * 1.01,
                "option_type": side,
                "expiry": pd.Timestamp("2026-01-30"),
                "contract_symbol": f"TEST-{side}",
                "volume": 1,
                "openInterest": 1,
                "lastTradeDate": pd.Timestamp("2025-12-31T15:00:00Z"),
            }
        )
    return pd.DataFrame(rows)


def test_historical_snapshot_rejects_missing_inputs_instead_of_live_fetch():
    with pytest.raises(ValueError, match="Historical MarketSnapshot data is unavailable"):
        MarketSnapshot("TEST", as_of="2025-12-31")


def test_archived_snapshot_rejects_future_option_observations():
    chain = _option_chain()
    chain.loc[0, "lastTradeDate"] = pd.Timestamp("2026-01-02T15:00:00Z")
    with pytest.raises(ValueError, match="after cutoff"):
        MarketSnapshot(
            "TEST",
            spot=100,
            option_chain=chain,
            rate_curve={"1M": 0.04, "1Y": 0.04},
            dividend_yield=0.0,
            as_of="2025-12-31",
        )


def test_archived_snapshot_rejects_future_rate_and_source_observations():
    rates = pd.DataFrame(
        [{"1M": 0.04, "1Y": 0.04}],
        index=pd.to_datetime(["2026-01-02"]),
    )
    with pytest.raises(ValueError, match="after cutoff"):
        MarketSnapshot(
            "TEST",
            spot=100,
            option_chain=_option_chain(),
            rate_curve=rates,
            dividend_yield=0.0,
            as_of="2025-12-31",
            mode="ARCHIVED",
        )
    with pytest.raises(ValueError, match="after the requested cutoff"):
        MarketSnapshot(
            "TEST",
            spot=100,
            option_chain=_option_chain(),
            rate_curve={"1M": 0.04, "1Y": 0.04},
            dividend_yield=0.0,
            as_of="2025-12-31",
            mode="ARCHIVED",
            source_timestamps={"spot": "2026-01-02T12:00:00Z"},
        )


def test_complete_manual_snapshot_matches_direct_european_pricing():
    market = MarketSnapshot(
        "TEST",
        spot=100,
        option_chain=_option_chain(),
        rate_curve={"1M": 0.04, "1Y": 0.04},
        dividend_yield=0.0,
        as_of="2025-12-31",
        mode="MANUAL",
    )
    option = EuropeanOption(100, 30, "call")
    snapshot_price = option.price_from_market(
        market=market, vol_model="manual", vol=0.25, engine="bsm"
    )
    direct_price = option.price_bsm(
        100, market.get_rate(30), 0.25, market.get_dividend_yield(30)
    )
    assert snapshot_price == pytest.approx(direct_price)


def test_unavailable_sofr_anchor_warns_without_hardcoded_rate(monkeypatch):
    monkeypatch.setattr(
        "derivpricing.marketdata.rates.fetch_sofr_overnight_anchor",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("offline")),
    )
    market = MarketSnapshot(
        "TEST",
        spot=100,
        option_chain=_option_chain(),
        rate_curve={"1M": 0.04, "1Y": 0.04},
        dividend_yield=0.0,
        include_sofr=True,
    )
    assert market.sofr_anchor is None
    assert any("SOFR overnight anchor unavailable" in item for item in market.data_quality_warnings)


def test_archived_snapshot_correlation_never_fetches_live_history(monkeypatch):
    monkeypatch.setattr(
        "derivpricing.instruments.equity.market_adapter.estimate_historical_correlation",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network used")),
    )
    market = MarketSnapshot(
        "TEST",
        spot=100,
        option_chain=_option_chain(),
        rate_curve={"1M": 0.04, "1Y": 0.04},
        dividend_yield=0.0,
        as_of="2025-12-31",
        mode="ARCHIVED",
    )
    with pytest.raises(ValueError, match="never fetch current correlation history"):
        market.estimate_historical_correlation([type("Other", (), {"ticker": "OTHER"})()])


def test_archived_snapshot_uses_stored_correlation_matrix():
    market = MarketSnapshot(
        "TEST",
        spot=100,
        option_chain=_option_chain(),
        rate_curve={"1M": 0.04, "1Y": 0.04},
        dividend_yield=0.0,
        as_of="2025-12-31",
        mode="ARCHIVED",
        correlations={("TEST", "OTHER"): [[1.0, 0.42], [0.42, 1.0]]},
    )
    result = market.estimate_historical_correlation(
        [type("Other", (), {"ticker": "OTHER"})()]
    )
    assert result[0, 1] == pytest.approx(0.42)
