"""Compare wing screening on matched quotes across independent FoMo exports."""

import argparse

import numpy as np
import pandas as pd

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption


def fit(quotes, screen):
    # Skip the live market loader for a frozen export.
    engine = volEngine.__new__(volEngine)
    engine.vols_df = quotes.copy()
    engine.calibrate_svi(screen_wings=screen)
    return engine


def compare(off, on):
    common = set(off.svi_params.days) & set(on.svi_params.days)
    # Screening off retains all input quotes. Only score successful paired fits.
    frame = on.svi_quotes.loc[on.svi_quotes.days.isin(common)].reset_index(drop=True)
    for label, engine in (("off", off), ("on", on)):
        p = engine.svi_params.set_index("days").loc[frame.days].reset_index(drop=True)
        x = frame.log_moneyness - p.m
        w = p.a + p.b * (p.rho * x + np.hypot(x, p.sigma))
        error = 100 * (np.sqrt(w * 365 / frame.days) - frame.iv_mid)
        if not np.isfinite(error).all():
            raise ValueError("Nonfinite fitted error")
        frame[label] = error**2
        print(label, len(engine.svi_exclusions), "exclusions", engine.svi_failures,
              engine.svi_surface_checks())
        try:
            list(EuropeanOption(270, 31, "call")._local_grids(engine, 124))
        except (RuntimeError, ValueError) as exc:
            print("Dupire grid rejected", exc)
        else:
            print("Dupire grid constructed")
    by_day = frame.groupby("days")[["off", "on"]]
    result = np.sqrt(by_day.mean())
    result.insert(0, "quotes", by_day.size())
    result.loc["all"] = [len(frame), *np.sqrt(frame[["off", "on"]].mean())]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exports", nargs="+")
    for path in parser.parse_args().exports:
        data = pd.read_csv(path, float_precision="round_trip").rename(columns={
            "strike_usd": "strike", "forward_usd": "forward", "bid_usd": "bid",
            "ask_usd": "ask", "mid_usd": "mid", "iv_decimal": "iv_mid",
        })
        if data.snapshot_id.nunique() != 1 or data.ticker.nunique() != 1:
            raise ValueError("Select one ticker and snapshot per file.")
        data["log_moneyness"] = np.log(data.strike / data.forward)
        print(data.ticker.iloc[0], len(data), "input quotes")
        print(compare(fit(data, False), fit(data, True)).round(4).to_string())
