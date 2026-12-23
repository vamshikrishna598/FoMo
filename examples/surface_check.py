"""Offline SVI interpolation test. Alternate strikes are hidden from calibration."""

import numpy as np
import pandas as pd

from derivpricing.analytics.implied_vol import volEngine


def fit_surface():
    rows = []
    for days in (30, 60, 90, 120, 180):
        t = days / 365
        forward = 100 * np.exp(0.03 * t)
        for i, k in enumerate(np.linspace(-0.24, 0.24, 25)):
            # Smooth synthetic skew with a small deterministic quote perturbation.
            iv = 0.24 + 0.06 * t - 0.15 * k + 0.58 * k**2 + 0.0015 * np.sin(40 * k + t)
            rows.append(
                dict(
                    days=days,
                    forward=forward,
                    strike=forward * np.exp(k),
                    log_moneyness=k,
                    iv_mid=iv,
                    total_variance=t * iv**2,
                    held_out=bool(i % 2),
                )
            )
    quotes = pd.DataFrame(rows)
    # Start with implied volatilities, bypassing network access and price inversion.
    model = volEngine.__new__(volEngine)
    model.vols_df = quotes.loc[~quotes.held_out].copy()
    model.calibrate_svi()
    if model.svi_failures or len(model.svi_quotes) != 65:
        raise ValueError("Incomplete calibration")
    quotes["fit"] = [model.get_svi_iv(x.days, x.strike) for x in quotes.itertuples()]
    if not np.isfinite(quotes.fit).all():
        raise ValueError("Missing surface points")
    quotes["error_pts"] = 100 * (quotes.fit - quotes.iv_mid)
    return model, quotes


if __name__ == "__main__":
    model, quotes = fit_surface()
    for held_out, group in quotes.groupby("held_out"):
        print(
            "Holdout" if held_out else "Fit",
            len(group),
            "RMSE (vol points)",
            np.sqrt(np.mean(group.error_pts**2)),
            "max abs",
            group.error_pts.abs().max(),
        )
    print(model.svi_surface_checks())
