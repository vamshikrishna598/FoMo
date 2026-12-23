"""Replay 31-day calls using exported forwards and zero discounting for testing."""

import argparse

import numpy as np
import pandas as pd
from compare_svi import fit

from derivpricing.instruments.equity.EuropeanOption import EuropeanOption


def run(path, strike, paths):
    d = pd.read_csv(path, float_precision="round_trip").rename(columns={
        "strike_usd": "strike", "forward_usd": "forward", "bid_usd": "bid",
        "ask_usd": "ask", "mid_usd": "mid", "iv_decimal": "iv_mid",
    })
    if d.snapshot_id.nunique() != 1 or d.ticker.nunique() != 1:
        raise ValueError("One snapshot and ticker per export required")
    d["log_moneyness"] = np.log(d.strike/d.forward)
    engine = fit(d, True)
    f = float(d.loc[d.days == 31, "forward"].iloc[0])
    k = f if strike is None else strike
    trade = EuropeanOption(k, 31, "call")
    bsm = trade.price_bsm(f, 0., engine.get_svi_iv(31, k))
    rows = []
    for steps in (1, 12):
        mc = trade._dynamic_mc(engine, f, None, paths, 42, steps,
                               rate=0., include_diagnostics=True)
        info = mc.diagnostics
        rows.append(dict(ticker=d.ticker.iloc[0], strike=k, forward=f, paths=paths,
                         bsm=bsm, mc=mc.price, se=mc.standard_error,
                         mc_minus_pde=mc.price-info["local_pde"],
                         pde_minus_bsm=info["local_pde"]-bsm, **info))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export")
    parser.add_argument("--strike", type=float)
    parser.add_argument("--paths", type=int, default=100000)
    parser.add_argument("--output")
    args = parser.parse_args()
    table = run(args.export, args.strike, args.paths)
    print(table.to_string(index=False))
    if args.output:
        table.to_csv(args.output, index=False, float_format="%.9g")
