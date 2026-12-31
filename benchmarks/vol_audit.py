"""Offline validation. Run python -m benchmarks.vol_audit hosted/snapshot.json [snapshot ...]."""

import json
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
import QuantLib as ql
from scipy.special import ndtr

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.analytics.linear_call import call_slice
from derivpricing.analytics.svi_guard import derivatives, safe_extension
from derivpricing.validation.volatility import validate_heston_quantlib


def run(paths, heston=False):
    counts = Counter()
    errors = defaultdict(list)

    def grid(k, w, label):
        z = np.sqrt(w)
        x = np.exp(k)
        d = -k / z + z / 2
        c = ndtr(d) - x * ndtr(d - z)
        slope = np.diff(c) / np.diff(x)
        counts[label] += 1
        counts[label + " butterfly"] += int(np.any(np.diff(slope) < -1e-8))
        counts[label + " vertical"] += int(np.any((slope > 1e-9) | (slope < -1 - 1e-9)))
        counts[label + " bounds"] += int(
            np.any((c < np.maximum(1 - x, 0) - 1e-10) | (c > 1 + 1e-10))
        )

    for path in paths:
        data = json.loads(Path(path).read_text())
        for symbol, book in data["books"].items():
            frame = pd.DataFrame(book["rows"]).sort_values(["days", "strike"])
            for r in frame.itertuples():
                t = r.days / 365
                side = ql.Option.Call if r.option_type == "call" else ql.Option.Put
                iv = ql.blackFormulaImpliedStdDev(
                    side,
                    r.strike,
                    r.forward,
                    r.premium,
                    np.exp(-r.rate * t),
                    0.0,
                    0.25 * np.sqrt(t),
                    1e-12,
                    200,
                ) / np.sqrt(t)
                errors["stored IV"].append(r.iv_mid - iv)
                value = volEngine.implied_volatility(
                    book["spot"], r.strike, t, r.option_type, r.premium, r.rate, book["dividend"]
                )
                errors["engine IV"].append(value - iv)
            idx = frame.groupby("days").cumcount()
            size = frame.groupby("days").days.transform("size")
            hold = (idx % 4 == 2) & (idx < size - 1) & (size >= 7)
            a = volEngine.__new__(volEngine)
            a.spot = book["spot"]
            a.vols_df = frame[~hold].copy()
            a.calibrate_svi()
            for r in frame[hold].itertuples():
                counts["withheld"] += 1
                if r.days in a.svi_failures:
                    continue
                v = a.get_svi_iv(r.days, r.strike)
                if v is None:
                    continue
                errors["holdout vol pts"].append(100 * (v - r.iv_mid))
                side = ql.Option.Call if r.option_type == "call" else ql.Option.Put
                price = ql.blackFormula(
                    side,
                    r.strike,
                    r.forward,
                    v * np.sqrt(r.days / 365),
                    np.exp(-r.rate * r.days / 365),
                )
                counts["holdout inside"] += int(r.bid <= price <= r.ask)
            a.vols_df = frame
            a.calibrate_svi()
            counts["excluded"] += len(a.svi_failures)
            counts["removed wings"] += len(a.svi_exclusions)
            if a.svi_failures:
                print(data["date"], symbol, a.svi_failures)
            checks = a.svi_surface_checks()
            counts["adaptive butterfly"] += len(checks["butterfly"])
            counts["adaptive calendar"] += len(checks["calendar"])
            params = a.svi_params.to_numpy()
            df = a.svi_quotes
            for day, *p in params:
                g = df[df.days == day].sort_values("log_moneyness")
                try:
                    call_slice(g)
                    counts["linear allowed"] += 1
                except ValueError:
                    counts["linear blocked"] += 1
                x = g.log_moneyness.to_numpy()
                k = np.linspace(min(x), max(x), 1001)
                grid(k, derivatives(p, k)[0], "svi")
                grid(k, np.interp(k, x, g.total_variance), "raw linear")
                grid(k, np.interp(k, x, np.sqrt(derivatives(p, x)[0])) ** 2, "old chart")
                aa, b, rho, m, sigma = p
                f = g.forward.iloc[0]
                smile = ql.SviSmileSection(day / 365, f, [aa, b, sigma, rho, m])
                for y in k[::100]:
                    strike = f * np.exp(y)
                    errors["QL SVI"].append(a.get_svi_iv(day, strike) - smile.volatility(strike))
            end = None
            for (d, *p), (e, *q) in combinations(params, 2):
                g = df[df.days.isin([d, e])].groupby("days").log_moneyness
                if g.min().max() >= g.max().min():
                    continue
                k = np.linspace(g.min().max(), g.max().min(), 1001)
                left, r = derivatives(p, k), derivatives(q, k)
                counts["calendars"] += 1
                counts["calendar failures"] += int((r[0] - left[0]).min() < -1e-12)
                if np.any((params[:, 0] > d) & (params[:, 0] < e)):
                    continue
                if e == params[-1, 0]:
                    end = k, left, r, d, e, p, q
                for u in np.arange(1, 20) / 20:
                    grid(k, left[0] + u * (r[0] - left[0]), "blend")
            if end is None:
                counts["no extension support"] += 1
                continue
            k, left, r, d, e, p, q = end
            for day in range(1, 31):
                w = r[0] + day / (e - d) * (r[0] - left[0])
                grid(k, w, "old extension")
                if safe_extension(tuple(p), tuple(q), min(k), max(k), day / (e - d)):
                    grid(k, w, "extension")
                else:
                    counts["blocked"] += 1
            if heston:
                frame["mid"] = frame.premium
                frame["rate_cc"] = frame.rate
                frame["dividend_yield"] = 0.0
                a.calibrate_heston(
                    holdout_day=sorted(frame.days.unique())[-2],
                    start=dict(v0=0.05, kappa=2, theta=0.06, xi=0.5, rho=-0.5),
                )
                h = a.heston_checks
                print(
                    data["date"],
                    symbol,
                    h["holdout_iv_rmse_pts"],
                    h["holdout_inside_pct"],
                    h["feller_ok"],
                    h["at_bound"],
                )
    for params in [
        (0.04, 2, 0.04, 0.3, -0.5),
        (0.09, 0.8, 0.05, 0.7, -0.8),
        (0.025, 4, 0.06, 0.4, 0.25),
    ]:
        model = dict(zip(("v0", "kappa", "theta", "xi", "rho"), params))
        for day in [1, 7, 30, 180, 365, 730]:
            for strike in [80, 95, 100, 105, 120]:
                res = validate_heston_quantlib(100, strike, day, 0.03, model, dividend_yield=0.01)
                errors["QL Heston"].append(res.production_result - res.reference_result)
    print(dict(counts))
    for key, values in errors.items():
        print(
            key,
            len(values),
            "rmse",
            np.sqrt(np.mean(np.square(values))),
            "max",
            max(map(abs, values)),
        )


if __name__ == "__main__":
    run(
        [x for x in sys.argv[1:] if x != "--heston"] or ["hosted/snapshot.json"],
        "--heston" in sys.argv,
    )
