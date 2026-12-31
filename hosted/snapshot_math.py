"""DoltHub snapshot preparation and volatility fitting."""
import logging
from collections import Counter
from datetime import timezone
from math import exp, isfinite, log
from zoneinfo import ZoneInfo

import pandas as pd

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.analytics.interpol_r import interpolate_rate_curve as interpolate_rate_curve
from derivpricing.marketdata.rates import fetch_treasury_yield_curve as fetch_treasury_yield_curve

NY = ZoneInfo("America/New_York")
logbook = logging.getLogger(__name__)


def extract(chain, days, expiry, spot, rate, q, now, counts=None):
    if counts is None:
        counts = Counter()
    f = spot * exp((rate - q) * days / 365)
    rows = []
    for side, frame in [("put", chain.puts), ("call", chain.calls)]:
        if frame is None:
            continue
        for x in frame.itertuples():
            counts["contracts"] += 1

            def numeric(key):
                try:
                    value = float(getattr(x, key, None))
                    return value if isfinite(value) else float("nan")
                except (ValueError, TypeError):
                    return float("nan")

            k = numeric("strike")
            if not 0.75 * spot <= k <= 1.25 * spot or (k < f) != (side == "put"):
                continue
            counts["eligible"] += 1
            bid, ask, last = map(numeric, ("bid", "ask", "lastPrice"))
            stamp = pd.to_datetime(getattr(x, "lastTradeDate", pd.NaT), utc=True, errors="coerce")
            stamp = None if pd.isna(stamp) else stamp.to_pydatetime().astimezone(timezone.utc)
            if 0 < bid <= ask and ask <= 1.6 * bid:
                premium = (bid + ask) / 2
                basis = "Mid"
            elif (
                not (bid > 0 and ask > 0)
                and stamp
                and 0 <= (now - stamp).total_seconds() <= 4 * 86400
                and isfinite(last)
                and last > 0
            ):
                premium = last
                basis = "Last trade"
            else:
                continue
            counts["priced"] += 1
            try:
                iv = volEngine.implied_volatility(spot, k, days / 365, side, premium, rate, q)
            except (ValueError, ArithmeticError):
                counts["solver_errors"] += 1
                continue
            if iv is None or not 0.02 <= iv <= 2:
                continue
            counts["ivs"] += 1
            rows.append(
                dict(
                    days=days,
                    expiry=expiry,
                    strike=k,
                    option_type=side,
                    forward=f,
                    log_moneyness=log(k / f),
                    iv_mid=float(iv),
                    rate=rate,
                    total_variance=iv**2 * days / 365,
                    basis=basis,
                    premium=premium,
                    trade_time=stamp.isoformat() if stamp else None,
                    fit=None,
                )
            )
    return sorted(rows, key=lambda x: x["strike"])


def calibrate(rows):
    if len(rows) < 5:
        return
    engine = volEngine.__new__(volEngine)
    engine.vols_df = pd.DataFrame(rows)
    try:
        engine.calibrate_svi()
        params = {p.days: [float(p.a), float(p.b), float(p.rho), float(p.m), float(p.sigma)]
                  for p in engine.svi_params.itertuples()}
        for x in rows:
            if x["days"] in engine.svi_failures:
                continue
            v = engine.get_svi_iv(x["days"], x["strike"])
            if v is not None and isfinite(v) and 0.02 <= v <= 2:
                x["fit"] = float(v)
                x["svi"] = params[x["days"]]
    except Exception:
        logbook.warning("Incomplete SVI fit. Observations remain available.", exc_info=True)


def surface_ready(rows):
    """Match the minimum overlap and point count required by the hosted plot."""
    by_day = {}
    for row in rows:
        if row["fit"] is not None:
            by_day.setdefault(row["days"], []).append(row["log_moneyness"])
    slices = [points for points in by_day.values() if len(points) >= 5]
    return len(slices) >= 2 and max(map(min, slices)) < min(map(max, slices))


