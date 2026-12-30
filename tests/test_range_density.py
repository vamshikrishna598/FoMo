import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from scipy.integrate import quad

from hosted.range_density import StickyDensity, calibrate, point
from hosted.spx_smile import WINGS, black, fit

ROOT = Path(__file__).resolve().parents[1] / 'hosted'


def test_density_and_holdout():
    marks = json.loads((ROOT / 'spx_marks.json').read_text())
    held = json.loads((ROOT / 'density_holdout.json').read_text())
    errors = []
    for day, quotes in held.items():
        x = marks[day]
        days = (date.fromisoformat(day) - date.fromisoformat(x['previous'])).days
        c, m, extra = x['center'], x['marks'], x.get('extra', [])
        prior = fit(c, m, days, extra=extra)
        mix = calibrate(prior, c, m, extra)
        f = prior.forward
        for power, expected in [(0, 1), (1, f)]:
            value = quad(lambda k: k**power * mix.density(k), f-3000, f+3000, points=[f])[0]
            assert value == pytest.approx(expected, rel=1e-8)
        surface = StickyDensity(mix, f+5, .93, f-100, f+100)
        for k in [f-20, f+20]:
            def call(strike):
                return black(f+12, strike, .95*surface.shape(strike)[0], 'c')
            tail, density = point(surface.shape(k), f+12, k, .95)
            h = .05
            assert tail == pytest.approx((call(k-h)-call(k+h))/(2*h), abs=5e-7)
            assert density == pytest.approx((call(k-h)+call(k+h)-2*call(k))/h**2, abs=1e-7)
        used = {o for _, o in WINGS} | {o for o, _ in extra}
        for key, price in quotes.items():
            offset = int(key)
            assert offset not in used
            k, side = c+offset, 'p' if offset < 0 else 'c'
            baseline = black(f, k, prior.deviation(k), side)
            errors.append([v*prior.discount-price for v in (baseline, mix.premium(k, side))])
    assert len(errors) == 30
    assert np.sqrt(np.mean(np.square(errors), axis=0)) == pytest.approx(
        [0.15580035, 0.10093076], abs=1e-5
    )
