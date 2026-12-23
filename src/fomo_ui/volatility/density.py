"""Breeden-Litzenberger density extraction from calibrated SVI prices."""

import numpy as np

from derivpricing.analytics.volatility_research import (
    risk_neutral_density_from_svi,
    svi_call_prices,
)


def density_surface(snapshot, days, nodes=101, z_range=0.45):
    snapshot.vol_engine._ensure_svi()
    row = snapshot.vol_engine.svi_params.query("days == @days")
    if row.empty:
        raise ValueError(f"No SVI smile at {days} days.")
    params = row.iloc[0]
    forward = float(
        snapshot.vols_df.loc[snapshot.vols_df.days == days, "forward"].iloc[0]
    )
    strikes = forward * np.exp(np.linspace(-z_range, z_range, nodes))
    rate = float(snapshot.get_rate(days))
    time = days / 365
    params = params.to_dict()
    prices = np.asarray(
        svi_call_prices(
            strikes,
            forward,
            time,
            params,
            risk_free_rate=rate,
        )
    )
    density = risk_neutral_density_from_svi(
        strikes,
        forward,
        time,
        params,
        risk_free_rate=rate,
        validate=True,
    )
    probabilities = np.trapezoid(density, strikes)
    return {
        "days": int(days),
        "forward": forward,
        "strikes": strikes.tolist(),
        "call_prices": prices.tolist(),
        "density": density.tolist(),
        "numerical_mass": float(probabilities),
        "density_nonnegative": bool(np.all(density >= -1e-10)),
        "tail_complete": False,
        "warning": (
            "Density covers only the calibrated strike range and is not "
            "normalized or represented as complete risk-neutral tail support."
        ),
    }
