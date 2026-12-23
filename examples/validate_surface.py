"""Run the Desk 6.7 screened calibration and local volatility regression on CSV exports."""

import argparse

import numpy as np
import pandas as pd
from compare_svi import fit
from scipy.special import ndtr

from derivpricing.analytics.svi_guard import derivatives
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.validation.volatility.svi import adaptive_butterfly_minimum


def check_interpolation(engine):
    """Check convexity using normalized call prices, separately from g."""
    limits = engine.svi_quotes.groupby("days").log_moneyness.agg(["min", "max"])
    params = engine.svi_params.sort_values("days").to_numpy()
    for (left, *p), (right, *q) in zip(params, params[1:]):
        bounds = limits.loc[[left, right]]
        k = np.linspace(bounds["min"].max(), bounds["max"].min(), 1001)
        strikes = np.exp(k)
        if not np.all(np.diff(strikes) > 0):
            raise ValueError("No shared strike range")
        a, b = derivatives(p, k)[0], derivatives(q, k)[0]
        for u in np.linspace(0, 1, 21):
            z = np.sqrt((1-u)*a + u*b)
            calls = ndtr(-k/z + z/2) - strikes*ndtr(-k/z - z/2)
            changes = np.diff(np.diff(calls)/np.diff(strikes))
            if not np.all(changes >= -1e-8):
                raise ValueError(f"Call convexity failed between {left} and {right}")
    days = int(params[-1, 0])
    grids = EuropeanOption(100, days, "call")._local_grids(engine, days)
    daily = np.stack([v for _, v in grids])
    if daily.shape != (days, 513) or not np.isfinite(daily).all() or daily.min() <= 0:
        raise ValueError("Daily grid failed")
    print("Daily grid", daily.shape, daily.min(), daily.max())


def validate(path):
    data = pd.read_csv(path, float_precision="round_trip").rename(columns={
        "strike_usd": "strike", "forward_usd": "forward", "bid_usd": "bid",
        "ask_usd": "ask", "mid_usd": "mid", "iv_decimal": "iv_mid",
    })
    if data.snapshot_id.nunique() != 1 or data.ticker.nunique() != 1:
        raise ValueError("Provide one ticker and snapshot per export.")
    data["log_moneyness"] = np.log(data.strike / data.forward)
    e = fit(data, True)
    if e.svi_failures or set(e.svi_params.days) != set(data.days):
        raise ValueError(f"Incomplete coverage {e.svi_failures}")
    checks = e.svi_surface_checks()
    if any(checks.values()):
        raise ValueError(checks)
    check_interpolation(e)
    rows = []
    for p in e.svi_params.itertuples():
        q = e.svi_quotes[e.svi_quotes.days == p.days]
        k = q.log_moneyness
        minimum = adaptive_butterfly_minimum(p, k.min(), k.max())["minimum_g"]
        stats = e.svi_fit_stats[p.days]
        rows.append(dict(ticker=data.ticker.iloc[0], days=p.days, quotes=len(k),
                         rmse_pts=stats["surface_rmse"], minimum_g=minimum,
                         retry=stats["solver_retry"], repair=stats["density_repair"]))
    forward = float(data.loc[data.days == 31, "forward"].iloc[0])
    option = EuropeanOption(forward, 31, "call")
    grid = np.stack([s for _, s in option._local_grids(e, 124)])
    if grid.shape != (124, 513) or not np.isfinite(grid).all() or grid.min() <= 0:
        raise ValueError("Invalid local volatility grid")
    # Zero discount rate is a test convention. The CSV supplies the forward.
    mc = option._dynamic_mc(e, forward, None, 20000, 42, 4, rate=0.)
    if not (np.isfinite([mc.price, mc.standard_error]).all() and mc.price > 0):
        raise ValueError("Invalid simulation")
    table = pd.DataFrame(rows)
    print(data.ticker.iloc[0], len(data), len(e.svi_quotes), checks, grid.shape,
          grid.min(), grid.max(), mc.price, mc.standard_error,
          np.sqrt(np.average(table.rmse_pts**2, weights=table.quotes)))
    return table


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exports", nargs="+")
    parser.add_argument("--output")
    args = parser.parse_args()
    result = pd.concat([validate(path) for path in args.exports], ignore_index=True)
    if args.output:
        result.to_csv(args.output, index=False, float_format="%.8f")
