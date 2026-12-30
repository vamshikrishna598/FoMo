"""Publisher-only replay. No web-worker dependencies or target IVs."""

import json
from datetime import datetime, time
from math import isfinite, log
from zoneinfo import ZoneInfo

from scipy.optimize import brentq

from derivpricing.instruments.equity import AmericanOption, EuropeanOption

from .calibration import smile

NY = ZoneInfo("America/New_York")
IST = ZoneInfo("Asia/Kolkata")
MAX_AGE = 60_000
SIDES = {"C": "call", "P": "put"}


def flow_url(day, expiry, side, strike):
    contract = f"opra-spy{expiry:%Y%m%d}{side.lower()}{strike:g}"
    return (
        "https://chartexchange.com/backend/api/optionflow?symbols=nyse-spy"
        f"&contract={contract}&day={day}&mode=prints&sort=time&dir=desc&per=25"
    )


def read_flow(raw, day, expiry, side, strike, close):
    data = json.loads(raw)
    if data.get("error") or data.get("day") != str(day) or data.get("mode") != "prints":
        raise ValueError("No matching free session")
    result = []
    for r in data["rows"]:
        if r["contractOcc"] != f"SPY{expiry:%y%m%d}{side}{strike * 1000:08d}" or r["date"] != str(
            day
        ):
            raise ValueError("Wrong session or contract")
        try:
            stamp = int(r["timeMs"])
            local = datetime.fromtimestamp(stamp / 1000, NY)
            bid, ask = map(float, r["bidAsk"].split(" - "))
            spot = float(r["underlying"])
            if (
                local.date() != day
                or not time(9, 30) <= local.time() <= close
                or not 0 < bid <= ask < float("inf")
                or not 0 < spot < float("inf")
                or any("Canc" in c for c in r["conditions"])
            ):
                continue
            result.append(
                dict(
                    ms=stamp,
                    k=strike,
                    side=side,
                    spot=spot,
                    bid=bid,
                    ask=ask,
                    market=float(r["price"]),
                    size=int(r["size"].replace(",", "")),
                    single=r["conditions"]
                    in (["AutoExec"], ["SLegAuctNonIso"], ["SLegAuctIso"], ["IntermarketSweep"]),
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return result


def earlier(t, r):
    return (
        0 < t["ms"] - r["ms"] <= MAX_AGE
        and r["k"] != t["k"]
        and 0 < r["bid"] <= r["ask"] <= r["bid"] * 1.02
    )


def tenor(r, expiry, tz, end):
    seconds = datetime.combine(expiry, end, tzinfo=tz).timestamp() - r["ms"] / 1000
    if seconds <= 0:
        raise ValueError("Expired")
    return seconds / 86400


def american(t, peers, expiry, rate):
    # Re-invert each peer midpoint at its own spot/time before rolling IV to the fill.
    eligible = [r for r in peers if earlier(t, r)]
    # Keep call/put financing differences out of the smile when both wings exist.
    same = [r for r in eligible if r["side"] == t["side"]]
    if any(r["k"] < t["k"] for r in same) and any(r["k"] > t["k"] for r in same):
        eligible = same
    chosen = []
    for direction in (-1, 1):
        candidates = [r for r in eligible if (r["k"] - t["k"]) * direction > 0]
        if not candidates:
            return None
        r = max(candidates, key=lambda x: (x["ms"], -abs(x["k"] - t["k"])))
        opt = AmericanOption(r["k"], tenor(r, expiry, NY, time(16)), SIDES[r["side"]])
        mid = (r["bid"] + r["ask"]) / 2
        iv = brentq(lambda v: opt.price_binomial(r["spot"], rate, v) - mid, 0.01, 2)
        chosen.append(
            dict(
                k=r["k"],
                side=r["side"],
                lag=(t["ms"] - r["ms"]) / 1000,
                iv=iv,
                spot=r["spot"],
                mid=mid,
            )
        )
    a, b = chosen
    weight = log(t["k"] / a["k"]) / log(b["k"] / a["k"])
    vol = a["iv"] + weight * (b["iv"] - a["iv"])
    opt = AmericanOption(t["k"], tenor(t, expiry, NY, time(16)), SIDES[t["side"]])
    return dict(price=opt.price_binomial(t["spot"], rate, vol), peers=chosen)


def european(t, peers, expiry, rate):
    """Normalized NIFTY event input only. Daily bhavcopies cannot supply this."""
    latest = {}
    for r in peers:
        if earlier(t, r):
            legs = latest.setdefault(r["k"], {})
            if r["side"] not in legs or r["ms"] > legs[r["side"]]["ms"]:
                legs[r["side"]] = r
    pairs = [
        (k, *((x[s]["bid"] + x[s]["ask"]) / 2 for s in "CP"))
        for k, x in latest.items()
        if "C" in x and "P" in x and abs(x["C"]["ms"] - x["P"]["ms"]) <= 1000
    ]
    if not any(k < t["k"] for k, *_ in pairs) or not any(k > t["k"] for k, *_ in pairs):
        return None
    days = tenor(t, expiry, IST, time(15, 30))
    f, v, strikes = smile(t["k"], days, rate, pairs)
    pv = EuropeanOption(t["k"], days, SIDES[t["side"]]).price_bsm(f, rate, v, q=rate)
    return dict(price=pv, strikes=strikes)


def replay(day, expiry, rate, rate_day, strike, get, *, all_fills=False):
    """Latest qualifying single-leg execution per side in the sampled prints."""
    import exchange_calendars as xc

    if not rate_day < day < expiry or (day - rate_day).days > 7 or not isfinite(rate):
        raise ValueError("Use a known prior rate and a live expiry")
    close = xc.get_calendar("XNYS").session_close(str(day)).tz_convert(NY).time()

    def read(side, k):
        url = flow_url(day, expiry, side, k)
        return read_flow(get(url), day, expiry, side, k, close)

    targets = {s: read(s, strike) for s in SIDES}
    peers = []
    for k in wing_strikes(strike):
        for right in SIDES:
            try:
                peers.extend(read(right, k))
            except (ValueError, OSError, KeyError):
                continue
    results = []
    for side, trades in targets.items():
        for t in sorted(trades, key=lambda x: -x["ms"]):
            if not t["single"] or t["size"] <= 0 or not 0 < t["market"] < float("inf"):
                continue
            try:
                fit = american(t, peers, expiry, rate)
            except ValueError:
                continue
            if fit:
                results.append(
                    dict(
                        **t,
                        **fit,
                        rate=rate,
                        rateDay=str(rate_day),
                        day=str(day),
                        expiry=str(expiry),
                        clock=datetime.fromtimestamp(t["ms"] / 1000, NY).strftime("%H:%M:%S.%f")[
                            :-3
                        ],
                        url=flow_url(day, expiry, side, strike),
                    )
                )
                if not all_fills:
                    break
    return results


def summarize(fills):
    result = []
    for side in SIDES:
        rows = [r for r in fills if r["side"] == side]
        if not rows:
            continue

        matched = [r for r in rows if all(x["side"] == side for x in r["peers"])]

        def weighted(key):
            return sum(r[key] * r["size"] for r in rows) / sum(r["size"] for r in rows)

        result.append(
            dict(
                **max(rows, key=lambda r: r["ms"]),
                total=len(rows),
                sameSide=len(matched),
                samePassed=sum(abs(r["price"] / r["market"] - 1) <= 0.015 for r in matched),
                passed=sum(abs(r["price"] / r["market"] - 1) <= 0.015 for r in rows),
                inside=sum(r["bid"] <= r["price"] <= r["ask"] for r in rows),
                vwap=weighted("market"),
                weighted=weighted("price"),
            )
        )
    return result


def collect(day, expiry, strike):
    """Run off the Render request path with a prior-session curve."""
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta

    from .public_sources import fetch
    from .snapshot_math import fetch_treasury_yield_curve, interpolate_rate_curve

    curve = fetch_treasury_yield_curve(10, valuation_date=day - timedelta(days=1))
    rate = float(interpolate_rate_curve(curve, (expiry - day).days)[0])

    def load(url):
        try:
            return fetch(url)
        except OSError:
            return b""

    urls = [flow_url(day, expiry, s, strike) for s in SIDES]
    cache = {url: load(url) for url in urls}
    for s, url in zip(SIDES, urls):
        if not read_flow(cache[url], day, expiry, s, strike, time(16)):
            return []
    others = [flow_url(day, expiry, s, k) for k in wing_strikes(strike) for s in SIDES]
    with ThreadPoolExecutor(3) as pool:
        cache.update(zip(others, pool.map(load, others)))
    return summarize(
        replay(day, expiry, rate, curve.index[-1].date(), strike, cache.__getitem__, all_fills=True)
    )


def wing_strikes(strike):
    # Six adjacent strikes and the next liquid round strikes beyond that window.
    return [
        ((strike - 7) // 5) * 5,
        *range(strike - 6, strike),
        *range(strike + 1, strike + 7),
        ((strike + 11) // 5) * 5,
    ]


if __name__ == "__main__":
    import sys
    from datetime import date

    values = collect(
        date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2]), int(sys.argv[3])
    )
    print(json.dumps(values, allow_nan=False))


def publish(snapshot, prior):
    """An optional failed collection must never replace an EOD comparison."""
    import logging
    import subprocess
    import sys

    from .daily import select

    card = snapshot["comparisons"]["american"]
    if card.get("basis") != "direct":
        return
    try:
        day = snapshot["date"]
        target = select(snapshot["books"]["SPY"], "put")[0]
        strike = int(target["strike"])
        if strike != target["strike"]:
            return
        saved = (prior or {}).get("comparisons", {}).get("american", {}).get("fills", [])
        reuse = [
            r
            for r in saved
            if r["day"] == day and r["expiry"] == target["expiry"] and r["k"] == strike
        ]
        if reuse:
            card["fills"] = reuse
        if len(reuse) == 2:
            return
        proc = subprocess.run(
            [sys.executable, "-m", "hosted.vanilla_replay", day, target["expiry"], str(strike)],
            timeout=145,
            capture_output=True,
            text=True,
            check=True,
        )
        fresh = json.loads(proc.stdout)
        if len(fresh) > len(reuse):
            card["fills"] = fresh
    except Exception as exc:
        logging.warning("SPY execution replay unavailable (%s)", type(exc).__name__)
