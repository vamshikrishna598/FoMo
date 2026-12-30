import json
from datetime import date, datetime, time
from pathlib import Path

import pytest

from hosted.vanilla_replay import IST, american, earlier, european, read_flow, summarize

HISTORY = json.loads(Path("hosted/vanilla_history.json").read_text())


def test_no_lookahead_or_target_leakage():
    t = dict(ms=99999, k=736)
    r = dict(ms=99998, k=735, bid=9, ask=9.1)
    assert earlier(t, r)
    for changes in (
        dict(ms=99999),
        dict(ms=100000),
        dict(ms=39998),
        dict(k=736),
        dict(bid=0),
        dict(ask=8),
        dict(ask=10),
    ):
        assert not earlier(t, {**r, **changes})


def test_spy_archive_reprice():
    assert len(HISTORY) == 5
    for day in HISTORY:
        for r in day["american"]:
            quotes = [
                dict(
                    k=p["k"],
                    side=p["side"],
                    ms=r["ms"] - round(p["lag"] * 1000),
                    bid=p["mid"],
                    ask=p["mid"],
                    spot=p["spot"],
                )
                for p in r["peers"]
            ]
            t = {**r, "market": 99, "bid": 2, "ask": 3}
            history = [
                dict(**q, bid=q["mid"], ask=q["mid"])
                for pair in r["pairs"]
                for q in (pair["call"], pair["put"])
            ]
            answer = american(
                t, quotes, date.fromisoformat(r["expiry"]), r["rate"], history=history
            )
            assert answer["method"] == r["method"]
            assert answer["price"] == pytest.approx(r["price"], abs=1e-7)
            assert r["rateDay"] < day["day"]
            assert r["samePassed"] <= r["sameSide"] <= r["total"]


def test_nifty_needs_both_legs_at_each_prior_strike():
    ms = int(datetime(2026, 12, 29, 15, 0, tzinfo=IST).timestamp() * 1000)
    t = dict(ms=ms, side="C", k=25250)
    peers = [
        dict(k=k, side=s, ms=ms - 500, bid=p, ask=p)
        for k, c, v in [(25200, 447, 253), (25300, 395, 294)]
        for s, p in zip("CP", (c, v))
    ]
    expiry = date(2027, 1, 25)
    assert european(t, peers, expiry, 0.06)["price"] > 0
    assert european(t, peers[:-1], expiry, 0.06) is None
    peers[0]["ms"] -= 1500
    assert european(t, peers, expiry, 0.06) is None


def test_reject_unavailable_flow():
    with pytest.raises(ValueError):
        read_flow('{"error":"upgrade"}', date(2026, 12, 23), date(2027, 1, 29), "P", 736, time(16))


def test_weighted_results():
    a = dict(ms=1, side="C", price=10, bid=9.8, ask=10, market=10, size=3, peers=[{"side": "C"}])
    b = dict(a, ms=2, market=12, price=11, peers=[{"side": "P"}], size=1)
    r = summarize([a, b])[0]
    assert (r["weighted"], r["vwap"], r["total"], r["passed"], r["sameSide"]) == (
        10.25,
        10.5,
        2,
        1,
        1,
    )


def test_basis_is_causal_and_uses_median(monkeypatch):
    from hosted import vanilla_replay as v

    monkeypatch.setattr(v, "_peer_iv", lambda k, s, ms, spot, mid, expiry, rate: mid / 100)
    t = dict(ms=1798572554832, k=736, spot=736, side="C")

    def quote(k, s, lag, price):
        return dict(ms=t["ms"] - lag, k=k, spot=736, side=s, bid=price, ask=price)

    wings = [quote(k, "P", 5000, 12) for k in (735, 737)]
    history = [
        quote(k, s, 120000, 12 if s == "P" else price)
        for k, price in [(733, 12.2), (738, 12.4), (739, 18), (736, 22)]
        for s in "CP"
    ]
    history.extend(
        [
            quote(734, "C", 100, 30),
            quote(734, "P", -1, 10),
            quote(740, "P", 1800001, 10),
            quote(740, "C", 1800001, 30),
            quote(741, "P", 100000, 10),
            quote(741, "C", 3000, 30),
        ]
    )
    result = american(t, wings, date(2027, 1, 29), 0.04, history=history)
    assert [p["k"] for p in result["pairs"]] == [733, 738, 739]
    assert result["basis"] == pytest.approx(0.004)
    assert result["peers"][0]["adjusted"] == pytest.approx(0.124)
    reverse = american(
        dict(t, side="P"),
        [dict(w, side="C") for w in wings],
        date(2027, 1, 29),
        0.04,
        history=history,
    )
    assert reverse["peers"][0]["adjusted"] == pytest.approx(0.116)
    assert american(t, wings, date(2027, 1, 29), 0.04)["method"] == "unadjusted"
