"""Replay SVI on one FoMo volatility CSV without network or quote reinversion."""

import argparse

import numpy as np
import pandas as pd

from derivpricing.analytics.implied_vol import volEngine


def replay(path, days, strike):
    quotes = pd.read_csv(path, float_precision="round_trip").rename(columns={
        "strike_usd": "strike", "forward_usd": "forward", "bid_usd": "bid",
        "ask_usd": "ask", "mid_usd": "mid", "iv_decimal": "iv_mid",
    })
    if quotes.snapshot_id.nunique() != 1 or quotes.ticker.nunique() != 1:
        raise ValueError("Select one ticker and snapshot.")
    quotes["log_moneyness"] = np.log(quotes.strike / quotes.forward)
    for screen in (False, True):
        # Only SVI methods are used. The regular initializer requests live data.
        engine = volEngine.__new__(volEngine)
        engine.vols_df = quotes.copy()
        engine.calibrate_svi(screen_wings=screen)
        print("Wing screening", screen, "Excluded", engine.svi_exclusions)
        print(pd.DataFrame.from_dict(engine.svi_fit_stats, orient="index")[
            ["quotes", "standalone_rmse", "surface_rmse", "mean_error", "max_error"]
        ].round(4).to_string())
        print("SVI IV", days, strike, engine.get_svi_iv(days, strike))
        print("Supported range checks", engine.svi_surface_checks())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    parser.add_argument("--days", type=int, default=31)
    parser.add_argument("--strike", type=float, default=270)
    args = parser.parse_args()
    replay(args.csv, args.days, args.strike)
