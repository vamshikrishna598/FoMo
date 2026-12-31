from datetime import date

import numpy as np
import pytest

from derivpricing.analytics.american_iv import adjusted_spot, american_iv, american_price
from hosted.priority import earnings, spy_cash


def test_no_dividend_double_counting():
    assert spy_cash(date(2026, 12, 17)) == [(1, 1.88883)]
    assert not spy_cash(date(2026, 12, 18))
    assert not spy_cash(date(2027, 1, 29))
    assert adjusted_spot(100, 20, 0.05, [(21, 1)]) == 100
    assert earnings("AAPL", date(2026, 12, 29)) == [date(2027, 1, 28), date(2027, 2, 4)]
    assert not earnings("AMZN", date(2027, 3, 1))


def test_crr_vs_quantlib():
    q = pytest.importorskip("QuantLib")
    saved = q.Settings.instance().evaluationDate
    today = q.Date(2, 12, 2026)
    q.Settings.instance().evaluationDate = today
    dc = q.Actual365Fixed()

    def flat(r):
        return q.YieldTermStructureHandle(q.FlatForward(today, r, dc))

    errors = []
    try:
        for days in [28, 56]:
            for cash in [[], [(16, 1.88883)]]:
                schedule = q.DividendSchedule()
                for d, a in cash:
                    schedule.append(q.FixedDividend(a, today + d))
                process = q.BlackScholesMertonProcess(
                    q.QuoteHandle(q.SimpleQuote(730)),
                    flat(0.0),
                    flat(0.043),
                    q.BlackVolTermStructureHandle(
                        q.BlackConstantVol(today, q.NullCalendar(), 0.18, dc)
                    ),
                )
                fd = q.FdBlackScholesVanillaEngine(
                    process,
                    schedule,
                    400,
                    600,
                    2,
                    q.FdmSchemeDesc.Douglas(),
                    False,
                    -1.0,
                    q.FdBlackScholesVanillaEngine.Escrowed,
                )
                for k in (700, 730, 760):
                    for side, sign in [("call", 1), ("put", -1)]:
                        option = q.VanillaOption(
                            q.PlainVanillaPayoff(sign, k), q.AmericanExercise(today, today + days)
                        )
                        option.setPricingEngine(fd)
                        p = american_price(730, k, days, 0.043, side, 0.18, cash)
                        errors.append(abs(p - option.NPV()))
                        assert american_iv(730, k, days, 0.043, side, p, cash) == pytest.approx(
                            0.18, abs=1e-6
                        )
    finally:
        q.Settings.instance().evaluationDate = saved
    print("QuantLib", len(errors), max(errors), np.mean(errors))
    assert max(errors) < 0.02


def test_spline_and_calendar():
    import pandas as pd

    from derivpricing.analytics.local_smile import local_smile

    x = np.linspace(-0.12, 0.12, 9)
    f = pd.DataFrame(
        dict(
            days=np.repeat([14, 42], 9),
            log_moneyness=np.tile(x, 2),
            total_variance=np.repeat([0.001, 0.003], 9),
            forward=100,
        )
    )
    s = local_smile(f, 28)
    assert s(100) == pytest.approx(np.sqrt(0.002 * 365 / 28))
    assert s(150) is None
    f.loc[f.days == 42, "total_variance"] = 0.0005
    assert local_smile(f, 28) is None


def test_target_never_in_fit_and_session_keys(monkeypatch):
    import json

    from hosted import feed, priority

    book = json.loads(feed.seed.read_text())["books"]["AMZN"]
    d = sorted({r["days"] for r in book["rows"]})[-2]
    original = priority.surface

    def verify(frame, spot):
        assert d not in frame.days.values
        assert "fit" not in frame and "svi" not in frame
        return original(frame, spot)

    monkeypatch.setattr(priority, "surface", verify)
    r = priority.evaluate(book)
    assert r["after"]["priced"] == r["before"]["priced"] > 0
    assert priority.history(book)[-1]["asof"] == book["asof"]
    book["rows"][0]["premium"] += 0.1
    assert all(r["asof"] < book["asof"] for r in priority.history(book))


def test_same_contract_must_meet_both_conditions():
    from types import SimpleNamespace

    from hosted.priority import measure

    narrow = SimpleNamespace(bid=9.99, ask=10.01, premium=10)
    wide = SimpleNamespace(bid=9.0, ask=11.0, premium=10)
    result = measure([(narrow, 10.20), (wide, 10.7), (wide, 10.1)])
    assert result["inside"] == result["under5"] == 2
    assert result["both"] == 1


def test_outside_event_cannot_dilute_bracket_variance():
    from types import SimpleNamespace

    import pandas as pd

    from hosted.priority import event_iv

    engine = SimpleNamespace(
        svi_params=pd.DataFrame({"days": [20, 50]}),
        svi_quotes=pd.DataFrame({"days": [20, 50], "forward": [100, 100]}),
    )

    def get_iv(t, k, limit, event_day=None):
        if event_day is not None:
            assert 20 < event_day <= 50
            return 0.31
        return 0.2 if t == 20 else 0.28

    engine.get_svi_iv = get_iv
    a = event_iv(engine, 40, 100, [35])
    assert event_iv(engine, 40, 100, [15, 35, 60]) == a
    assert event_iv(engine, 40, 100, [15, 60]) == 0.28
