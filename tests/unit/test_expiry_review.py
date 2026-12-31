from datetime import date
from math import sqrt

import numpy as np
import pytest

from derivpricing.analytics.expiry import variance_weight
from derivpricing.analytics.implied_vol import HestonModel
from derivpricing.validation.volatility import validate_heston_quantlib
from examples.surface_check import fit_surface
from hosted.event_calendar import event_day


def test_publication_and_time():
    assert event_day("AMZN", date(2026, 12, 24)) is None
    assert event_day("SPY", date(2026, 12, 29)) is None
    assert 37 < event_day("AMZN", date(2026, 12, 29)) < 38
    assert event_day("AMZN", date(2027, 2, 5)) is None


def test_clock():
    ts = np.linspace(20, 50, 301)
    u = np.array([variance_weight(20, 50, t, 0.002, 0.009, 31.1) for t in ts])
    assert u[0] == 0 and u[-1] == 1
    assert np.min(np.diff(u)) >= 0
    assert variance_weight(20, 50, 31, 0.002, 0.009, 31.1) == pytest.approx(0.0011 / 0.007)
    assert variance_weight(20, 50, 32, 0.002, 0.009, 31.1) == pytest.approx(0.0052 / 0.007)
    assert variance_weight(20, 50, 32, 0.002, 0.004, 31.1) == pytest.approx(0.4)
    with pytest.raises(ValueError):
        variance_weight(20, 50, 32, 0.002, 0.001, 31.1)


def test_event_smile_preserves_endpoints_and_no_arbitrage():
    from scipy.special import ndtr

    engine, _ = fit_surface()
    params = engine.svi_params
    first, last = params.days.iloc[:2]
    event = (first + last) / 2
    prev = None
    x = np.exp(np.linspace(-0.06, 0.06, 41))
    for t in (first, event - 0.1, event, event + 0.1, last):
        strikes = x * 100 * np.exp(0.03 * t / 365)
        v = np.array([engine.get_svi_iv(t, k, event_day=event) for k in strikes])
        if t in (first, last):
            np.testing.assert_allclose(v, [engine.get_svi_iv(t, k) for k in strikes])
        z = v * sqrt(t / 365)
        d = -np.log(x) / z + z / 2
        calls = ndtr(d) - x * ndtr(d - z)
        slopes = np.diff(calls) / np.diff(x)
        assert slopes.min() >= -1 - 1e-9 and slopes.max() <= 1e-9
        assert np.diff(slopes).min() >= -1e-9
        if prev is not None:
            assert (calls - prev).min() >= -1e-10
        prev = calls


def test_jump_fourier_independent_benchmarks():
    from derivpricing.models.black_scholes import BlackScholesModel

    p = dict(v0=0.04, theta=0.04, kappa=2, xi=0, rho=-0.4, event_day=30.1, event_variance=0.004)
    model = HestonModel(**p)
    for d in (30, 31, 90):
        vol = sqrt(0.04 + (0.004 * 365 / d if d > 30 else 0))
        assert model.call(100, 102, d, 0.03) == pytest.approx(
            BlackScholesModel(100, 102, 0.03, vol, d / 365).BSM_call(), abs=1e-9
        )
    pytest.importorskip("QuantLib")
    p["xi"] = 0.35
    errors = []
    for d in (30, 31, 90):
        for k in (85, 95, 100, 105, 115):
            r = validate_heston_quantlib(100, k, d, 0.03, p)
            errors.append(abs(r.production_result - r.reference_result))
    print("Heston + jump", max(errors))
    assert max(errors) < 1e-7


def test_review_excludes_target(monkeypatch):
    import json

    from hosted import feed
    from hosted.expiry_review import review, volEngine

    book = json.loads(feed.seed.read_text())["books"]["AMZN"]
    day = sorted({r["days"] for r in book["rows"]})[-2]
    original = volEngine.calibrate_svi

    def checked(self, *args, **kwargs):
        assert day not in self.vols_df.days.values
        assert "fit" not in self.vols_df
        return original(self, *args, **kwargs)

    monkeypatch.setattr(volEngine, "calibrate_svi", checked)
    report = review(book, include_heston=False)
    assert report["days"] == day
    assert report["models"]["SVI event"]["priced"] == report["models"]["SVI"]["priced"] > 0


def test_pinned_snapshot_does_not_reuse_changed_quotes():
    import json

    from hosted import feed
    from hosted.expiry_review import archived

    book = json.loads(feed.seed.read_text())["books"]["AMZN"]
    report = archived(book)
    assert report["asof"] == book["asof"]
    book["rows"][0]["premium"] += 0.01
    assert archived(book) is None
