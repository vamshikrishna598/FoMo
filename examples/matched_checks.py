"""Offline reference comparisons for the README contracts. Requires the validation extra."""

from math import exp, isfinite, sqrt

import numpy as np
import QuantLib as ql
from surface_check import fit_surface

from derivpricing.analytics.implied_vol import volEngine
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

today = ql.Date(2, 1, 2025)
dc = ql.Actual365Fixed()


def process(spot=100, rate=0.04, vol=0.25, dividend=0):
    def curve(y):
        return ql.YieldTermStructureHandle(ql.FlatForward(today, y, dc))

    return ql.BlackScholesMertonProcess(
        ql.QuoteHandle(ql.SimpleQuote(spot)),
        curve(dividend),
        curve(rate),
        ql.BlackVolTermStructureHandle(ql.BlackConstantVol(today, ql.NullCalendar(), vol, dc)),
    )


def compare(name, actual, reference, tolerance):
    error = abs(actual - reference)
    print(f"{name:27} {actual:14.9f} {reference:14.9f} {error:.3g} limit {tolerance:.3g}")
    if not isfinite(error) or error > tolerance:
        raise AssertionError(name)


def price(option, engine):
    option.setPricingEngine(engine)
    return option.NPV()


def options():
    print("QuantLib", ql.__version__)
    call = ql.Option.Call
    exercise = ql.EuropeanExercise(today + 90)
    payoff = ql.PlainVanillaPayoff(call, 100)
    vanilla = ql.VanillaOption(ql.PlainVanillaPayoff(call, 265), ql.EuropeanExercise(today + 30))
    ref = price(vanilla, ql.AnalyticEuropeanEngine(process(264.38, 0.0431, 0.30)))
    model = EuropeanOption(265, 30, "call").price_bsm(264.38, 0.0431, 0.30)
    compare("European vs QuantLib", model, ref, 1e-8)
    compare(
        "IV from QuantLib price",
        volEngine.implied_volatility(264.38, 265, 30 / 365, "call", ref, 0.0431),
        0.30,
        1e-9,
    )
    american = ql.VanillaOption(
        ql.PlainVanillaPayoff(ql.Option.Put, 100), ql.AmericanExercise(today, today + 365)
    )
    compare(
        "American vs QuantLib FD",
        AmericanOption(100, 365, "put").price_binomial(100, 0.03, 0.25, 4000, 0.01),
        price(american, ql.FdBlackScholesVanillaEngine(process(100, 0.03, 0.25, 0.01), 1000, 1000)),
        0.005,
    )
    digital = ql.VanillaOption(ql.CashOrNothingPayoff(call, 100, 1), exercise)
    compare(
        "Digital vs QuantLib",
        DigitalOption(100, 90, "call", "cash", 1).price_bsm(100, 0.04, 0.25),
        price(digital, ql.AnalyticEuropeanEngine(process())),
        1e-8,
    )
    barrier = ql.BarrierOption(ql.Barrier.DownOut, 90, 0, payoff, exercise)
    compare(
        "Barrier vs QuantLib",
        BarrierOption(100, 90, "call", 90, "down_out").price_analytic(100, 0.04, 0.25),
        price(barrier, ql.AnalyticBarrierEngine(process())),
        1e-8,
    )
    look = ql.ContinuousFixedLookbackOption(100, payoff, exercise)
    compare(
        "Lookback vs QuantLib",
        LookbackOption(100, 90, "call").price_analytic(100, 0.04, 0.25),
        price(look, ql.AnalyticContinuousFixedLookbackEngine(process())),
        1e-8,
    )
    days = (30, 60, 90)
    geo = ql.DiscreteAveragingAsianOption(
        ql.Average.Geometric, 1.0, 0, [today + d for d in days], payoff, exercise
    )
    asian = AsianOption(100, 90, "call", fixing_days=days)
    compare(
        "Geometric vs QuantLib",
        asian.price_geometric(100, 0.04, 0.25),
        price(geo, ql.AnalyticDiscreteGeometricAveragePriceAsianEngine(process())),
        1e-8,
    )
    # Condition on the first two fixings. Integrate the last lognormal payoff analytically.
    from scipy.special import ndtr, roots_hermitenorm

    def conditional(spot, strike, sigma):
        safe = np.maximum(strike, 1e-12)
        d = np.log(spot / safe) / sigma + sigma / 2
        return np.where(strike <= 0, spot - strike, spot * ndtr(d) - strike * ndtr(d - sigma))

    z, w = roots_hermitenorm(96)
    w = w / np.sqrt(2 * np.pi)
    dt = 30 / 365
    ratio = np.exp((0.04 - 0.25**2 / 2) * dt + 0.25 * sqrt(dt) * z)
    first = 100 * ratio[:, None]
    second = first * ratio
    avg = conditional(second * exp(0.04 * dt), 300 - first - second, 0.25 * sqrt(dt))
    reference = exp(-0.04 * 3 * dt) * (w @ avg @ w) / 3
    result = asian.price_mc(100, 0.04, 0.25, seed=42)
    compare("Asian vs quadrature", result.price, reference, 3 * result.standard_error)
    t = 90 / 365
    rho = 0.5
    one = 100 * np.exp((0.04 - 0.2**2 / 2) * t + 0.2 * sqrt(t) * z)
    forward = 100 * np.exp(0.04 * t - 0.5 * 0.3**2 * rho**2 * t + 0.3 * rho * sqrt(t) * z)
    reference = (
        exp(-0.04 * t) * w @ conditional(forward, 200 - one, 0.3 * sqrt((1 - rho**2) * t)) / 2
    )
    result = BasketOption(100, 90, "call", (0.5, 0.5)).price_mc(
        [100, 100], 0.04, [0.2, 0.3], [[1, 0.5], [0.5, 1]], seed=42
    )
    compare("Basket vs quadrature", result.price, reference, 3 * result.standard_error)


def surface():
    _, quotes = fit_surface()
    errors = []
    for row in quotes.itertuples():
        side = "call" if row.strike >= row.forward else "put"
        t = row.days / 365
        ref = ql.blackFormula(
            ql.Option.Call if side == "call" else ql.Option.Put,
            row.strike,
            row.forward,
            row.iv_mid * sqrt(t),
            exp(-0.03 * t),
        )
        iv = volEngine.implied_volatility(100, row.strike, t, side, ref, 0.03)
        errors.append(abs(iv - row.iv_mid) * 100)
    compare("Max IV gap (vol points)", max(errors), 0, 1e-6)
    for holdout, group in quotes.groupby("held_out"):
        actual = [
            EuropeanOption(k, int(d), "call" if k >= f else "put").price_bsm(100, 0.03, v)
            for k, d, f, v in zip(group.strike, group.days, group.forward, group.fit, strict=True)
        ]
        refs = [
            ql.blackFormula(
                ql.Option.Call if r.strike >= r.forward else ql.Option.Put,
                r.strike,
                r.forward,
                r.iv_mid * sqrt(r.days / 365),
                exp(-0.03 * r.days / 365),
            )
            for r in group.itertuples()
        ]
        rmse = np.sqrt(np.mean((np.array(actual) - refs) ** 2))
        print(
            "held out",
            holdout,
            "n",
            len(group),
            "IV RMSE",
            np.sqrt(np.mean(group.error_pts**2)),
            "price RMSE",
            rmse,
        )


def structured():
    trade = VarianceSwap(0.25, 365, 252, notional=100)
    f, k, prices = trade.flat_strip(100, 0.04, 0.30)
    var = trade.strip_variance(f, 0.04, k, prices)
    compare("Strip vs flat variance", var, 0.09, 1e-5)
    print("strip PV", trade.price(var, 0.04))
    bond = ConvertibleBond(1000, 730, 0.03, 10)
    floor = bond.bond_floor(0.04, 0.015)
    print("floor", floor)
    if bond.price(95, 0.04, 0.25, 0.015) < max(floor, 950):
        raise AssertionError("Below debt or conversion floor")
    compare(
        "Convertible 1000 vs 2000",
        bond.price(95, 0.04, 0.25, 0.015),
        bond.price(95, 0.04, 0.25, 0.015, steps=2000),
        0.01,
    )
    note = Autocallable((100, 100), (90, 180, 270, 365), 0.02)

    def simulate(n, seed):
        return note.price_mc([100, 100], 0.04, [0.2, 0.3], [[1, 0.5], [0.5, 1]], paths=n, seed=seed)

    a, b = simulate(100000, 42), simulate(500000, 17)
    compare(
        "Autocall alternate seed",
        a.price,
        b.price,
        3 * np.hypot(a.standard_error, b.standard_error),
    )
    ledger = note.cashflows([[75, 100], [100, 102], [90, 89], [50, 48]])
    if ledger.day.tolist() != [90, 180] or not ledger.autocalled.iloc[-1]:
        raise AssertionError("Incorrect early redemption date")
    np.testing.assert_allclose(ledger.coupon, [0, 40])
    np.testing.assert_allclose(ledger.principal, [0, 1000])
    print(ledger.to_string(index=False))


if __name__ == "__main__":
    previous = ql.Settings.instance().evaluationDate
    try:
        ql.Settings.instance().evaluationDate = today
        options()
        surface()
        structured()
    finally:
        ql.Settings.instance().evaluationDate = previous
