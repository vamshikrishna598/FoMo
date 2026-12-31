"""Independent, offline checks of the volatility engine."""

from math import exp, log, sqrt

import numpy as np
import pytest
from scipy.stats import lognorm

from derivpricing.analytics import volatility_research as vr
from derivpricing.analytics.implied_vol import volEngine
from derivpricing.analytics.svi_guard import safe_extension
from derivpricing.validation.volatility import validate_heston_quantlib
from examples.surface_check import fit_surface
from hosted.smile_dynamics import mapped
from hosted.spx_smile import Smile


def test_reject_hidden_arbitrage():
    for prices in ([30, 22, 18, 12, 10], [35, 23, 16, 12, 10]):
        assert not vr.validate_call_price_grid(
            [80, 90, 100, 110, 120], prices, forward=100, expiry=1
        )["valid"]
    assert not safe_extension(
        (0.017943, 0.012853, -0.788354, 0.072657, 0.00001),
        (0.020815, 0.015333, -0.922428, 0.073103, 0.153645),
        -0.22,
        0.17,
        1 / 14,
    )
    with pytest.raises(ValueError):
        vr.validate_svi_surface_calendar([0, 1], [(0.04, 0, 0, 0, 0.1)] * 2, [-0.1, 0, 0.1])


def test_svi_minimum_and_density():
    p = vr.SVIParameters(-0.01, 0.2, -0.5, 0, 0.2)
    assert p.minimum_variance == pytest.approx(vr.svi_total_variance(0.1 / sqrt(0.75), p))
    strikes = np.linspace(70, 130, 31)
    density = vr.risk_neutral_density_from_svi(strikes, 100, 1, (0.04, 0, 0, 0, 0.1))
    ref = lognorm.pdf(strikes, s=0.2, scale=100 * exp(-0.02))
    print("density", max(abs(density - ref)))
    np.testing.assert_allclose(density, ref, atol=1e-14, rtol=0)


def test_black_roundtrip():
    ql = pytest.importorskip("QuantLib")
    from scipy.integrate import quad

    integrated = []
    errors = []
    for t in (1 / 365, 7 / 365, 30 / 365, 1, 2):
        for rate in (-0.01, 0.04):
            for vol in (0.05, 0.2, 0.8):
                f = 100 * exp((rate - 0.015) * t)
                for n in (0, 1, 3, 6, 9):
                    for side, j in [("put", -1), ("call", 1)]:
                        k = f * exp(j * n * vol * sqrt(t))
                        price = ql.blackFormula(j, k, f, vol * sqrt(t), exp(-rate * t))
                        scalar = volEngine.implied_volatility(100, k, t, side, price, rate, 0.015)
                        batch = volEngine.implied_volatilities(
                            100, [k], [t], [side], [price], rates=[rate], dividend_yields=[0.015]
                        )[0]
                        if n >= 6:
                            # Integrate the discounted payoff in the tail directly to
                            # separate reference CDF cancellation from solver error.
                            z = vol * sqrt(t)
                            cutoff = n + j * z / 2

                            def integrand(x):
                                return j * np.expm1(j * z * (x - cutoff)) * np.exp(-x * x / 2)

                            ref = (
                                k
                                * exp(-rate * t)
                                * quad(integrand, cutoff, 20, epsabs=1e-40)[0]
                                / sqrt(2 * np.pi)
                            )
                            exact = volEngine.implied_volatility(100, k, t, side, ref, rate, 0.015)
                            integrated.append(abs(exact - vol))
                        errors.extend([abs(scalar - vol), abs(batch - vol)])
    print("IV", len(errors), max(errors))
    print("integrated", len(integrated), max(integrated))
    assert max(integrated) < 1e-10
    assert max(errors) < 2e-8


def test_nonflat_dupire():
    ql = pytest.importorskip("QuantLib")
    engine, _ = fit_surface()

    def call(x, d):
        # Forward-normalized Black price, fixed x = K/F.
        vol = engine.get_svi_iv(d, x * 100 * exp(0.03 * d / 365))
        return ql.blackFormula(ql.Option.Call, x, 1.0, vol * sqrt(d / 365))

    errors = []
    for d in (45, 75, 105, 150):
        for x in np.exp(np.linspace(-0.1, 0.1, 9)):
            h = 0.0001
            gamma = (call(x + h, d) - 2 * call(x, d) + call(x - h, d)) / h**2
            ct = 365 * (call(x, d + 0.01) - call(x, d - 0.01)) / 0.02
            local = engine.dupire_vol(100 * x * exp(0.03 * d / 365), d)
            errors.append(abs(local - sqrt(2 * ct / (x * x * gamma))))
    print("local", len(errors), max(errors))
    assert max(errors) < 1e-6


def test_quantlib_does_not_change_date():
    ql = pytest.importorskip("QuantLib")
    saved = ql.Settings.instance().evaluationDate
    args = dict(v0=0.04, kappa=2, theta=0.04, xi=0.3, rho=-0.5)
    validate_heston_quantlib(100, 100, 90, 0.03, args)
    assert ql.Settings.instance().evaluationDate == saved
    with pytest.raises(ValueError):
        validate_heston_quantlib(100, 100, 90.5, 0.03, args)


def test_research_and_dynamics():
    ql = pytest.importorskip("QuantLib")
    a = np.random.default_rng(42).normal(0, 0.01, 120)
    expected = [np.linalg.norm(a[i : i + 21]) * sqrt(252 / 21) for i in range(100)]
    np.testing.assert_allclose(vr.rolling_realized_volatility(a, 21), expected)
    np.testing.assert_allclose(
        vr.forward_variance_matrix([0.25, 0.5, 1], [0.2, 0.25, 0.3])[0, 1:], [0.085, 0.08 / 0.75]
    )
    smile = Smile(100, 1.0, (0.2, -0.08, 0.25), 70, 130)
    errs = []
    for delta in [True, False]:
        for scale in [0.5, 0.8, 1.0]:
            for strike in [96.0, 100.0, 104.0]:
                w, slope = mapped(smile, 101, strike, scale, delta)

                def call(k):
                    return ql.blackFormula(1, k, 101.0, mapped(smile, 101, k, scale, delta)[0])

                d2 = log(101 / strike) / w - w / 2
                tail = ql.CumulativeNormalDistribution()(d2) - ql.NormalDistribution()(d2) * slope
                errs.append(abs(tail - (call(strike - 0.001) - call(strike + 0.001)) / 0.002))
    print("dynamics", len(errs), max(errs))
    assert max(errs) < 1e-7


def test_guarded_linear_pricing():
    import pandas as pd

    from derivpricing.analytics.linear_call import pricing_iv

    engine = volEngine.__new__(volEngine)
    frame = pd.DataFrame(
        {
            "days": [30] * 3 + [60] * 3,
            "log_moneyness": [-0.1, 0, 0.1] * 2,
            "total_variance": [0.004] * 3 + [0.008] * 3,
            "forward": [100] * 6,
        }
    )
    engine.vols_df = frame
    assert pricing_iv(engine, 30, 100) == pytest.approx(sqrt(0.004 * 365 / 30))
    from scipy.special import ndtr, ndtri

    u = 15.5 / 30
    cdf = (1 - u) * ndtr(sqrt(0.004) / 2) + u * ndtr(sqrt(0.008) / 2)
    assert pricing_iv(engine, 45.5, 100) == pytest.approx(2 * ndtri(cdf) * sqrt(365 / 45.5))
    assert pricing_iv(engine, 45, 200) is None
    frame.loc[3:, "total_variance"] = 0.002
    with pytest.raises(ValueError, match="cross"):
        pricing_iv(engine, 45, 100)
    frame.loc[1, "total_variance"] = 0.25
    with pytest.raises(ValueError, match="Unsafe"):
        pricing_iv(engine, 30, 100)


def test_delta_and_skew():
    ql = pytest.importorskip("QuantLib")
    for kind, sign in [("call", 1), ("put", -1)]:
        for k in (70, 90, 100, 110, 130):
            ref = ql.BlackCalculator(ql.PlainVanillaPayoff(sign, k), 100, 0.2).deltaForward()
            d = vr.forward_delta(k, 100, 1, 0.2, kind)
            assert abs(d - ref) < 1e-13
            assert vr.forward_delta_to_strike(d, 100, 1, 0.2, kind) == pytest.approx(k)
    assert vr.forward_delta_to_strike(-1e-20, 100, 1, 0.2, "put") > 0
    smile = np.polynomial.Polynomial([0.2, -0.15, 0.4])
    left, m, r = smile(np.array([-0.1, 0, 0.1]))
    assert vr.smile_skew(left, r) == pytest.approx(smile.deriv()(0))
    assert vr.smile_curvature(left, m, r) == pytest.approx(smile.deriv(2)(0))
    assert vr.risk_reversal_butterfly(left, m, r) == pytest.approx((-0.03, 0.004))


def test_heston_calibration_prices():
    pytest.importorskip("QuantLib")
    from derivpricing.analytics.implied_vol import HestonModel, _heston_prices

    model = dict(v0=0.04, kappa=2, theta=0.04, xi=0.3, rho=-0.5)
    days = np.repeat([7, 90, 365], 5)
    strikes = np.tile([80, 95, 100, 105, 120], 3)
    t = days / 365
    a = 100 * np.exp(-0.01 * t)
    b = strikes * np.exp(-0.03 * t)
    puts = b < a
    values = _heston_prices(HestonModel(**model), np.log(a / b), t, a, b, puts)
    calls = [
        validate_heston_quantlib(
            100, float(k), int(day), 0.03, model, dividend_yield=0.01
        ).reference_result
        for k, day in zip(strikes, days)
    ]
    np.testing.assert_allclose(values, calls + np.where(puts, b - a, 0), atol=1e-8, rtol=0)
