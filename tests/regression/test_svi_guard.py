import numpy as np
import pandas as pd
import pytest

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.analytics.svi_guard import denominator, derivatives, safe_interval
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.marketdata.resolution import create_demo_snapshot


def test_guard_detects_narrow_negative_density():
    p = (.00118, .0258, .566, .0368, .00003)
    assert denominator(p, .038) < 0
    assert not safe_interval(p, -.05, .045)
    assert safe_interval((.01, .01, 0., 0., .1), -.2, .2, short=True)


def test_guard_rejects_unsafe_bridge():
    # Both endpoints pass, yet the interior blend has negative density.
    a = (.0003, .02, .5, .09, .0001)
    b = (.003, 0., 0., 0., .1)
    k = np.linspace(.09999, .10001, 21)
    assert (denominator(a, k) > 0).all()
    assert (denominator(b, k) > 0).all()
    w, v, c = .77*derivatives(a, .1) + .23*derivatives(b, .1)
    assert (1 - .1*v/(2*w))**2 - v*v/4*(1/w+.25) + c/2 < 0
    assert not safe_interval(b, k.min(), k.max(), a)


def test_svi_refits_bad_density_before_local_pricing():
    market = create_demo_snapshot("DEMO").vol_engine
    rows = []
    for days, p in [(8, (.00118, .026, .566, .0368, .00003)), (31, (.009, .01, 0, 0, .1))]:
        k = np.linspace(-.05, .05, 61)
        frame = market.vols_df.iloc[[0]*len(k)].copy()
        frame["days"] = days
        frame["strike"] = frame.forward * np.exp(k)
        frame["log_moneyness"] = k
        frame["iv_mid"] = np.sqrt(derivatives(p, k)[0]*365/days)
        rows.append(frame)

    engine = volEngine.__new__(volEngine)
    engine.vols_df = pd.concat(rows, ignore_index=True)
    assert len(engine.calibrate_svi(screen_wings=False)) == 2
    assert engine.svi_fit_stats[8]["density_repair"]
    assert engine.svi_surface_checks() == {"calendar": [], "butterfly": []}
    grids = list(EuropeanOption(100, 31, "call")._local_grids(engine, 124))
    assert len(grids) == 124
    assert all(np.isfinite(s).all() and (s > 0).all() for _, s in grids)
    assert engine.dupire_vol(1e6, 10) is None
    with pytest.raises(ValueError, match="denominator"):
        engine.dupire_vol(float(frame.forward.iloc[0]), 10, tolerance=1e9)
