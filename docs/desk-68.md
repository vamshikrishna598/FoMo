# Desk 6.8 | European model comparison

Run `python start_fomo.py` from this checkout. The UI layout and styling are unchanged. Hover over the calculation warning in Model Comparison for the Monte Carlo, local PDE, grid and wing diagnostics. Detailed rejection codes are preserved and mapped to the existing Reason column.

## What the comparison tests

- Deterministic engines retain the requested absolute tolerance, initially $0.02. European Monte Carlo rows compare the reference to the estimated 95% sampling interval. A missing reference requires review. Heston MC uses Heston Fourier. These limits exclude systematic error and are per comparison.
- The displayed Dupire difference still uses the ticket BSM price. The independent forward PDE prices the same local dynamics on a separate strike grid. The API's local row includes `diagnostics` with MC minus PDE, PDE minus ticket BSM, mesh change and wing stresses. A review remains if either sampling comparison fails or the PDE gap or grid change exceeds tolerance. A manual IV or another ticket volatility source can change the BSM benchmark independently of the local surface.
- The 6.7 screenshot reported a $0.4121 MC excess. The earlier export has a different forward and calibrated IV. The exact live discrepancy remains unverified. The replay below uses the original December 22 exports and makes no claim about that newer snapshot.

## Reproduction

Run the following after installation, from the project root. The exports remain private.

```bash
python examples/check_local_pricing.py "FoMo-AMZN-volatility (1).csv" --strike 270
python examples/check_local_pricing.py FoMo-MSFT-volatility.csv
python examples/check_local_pricing.py FoMo-AAPL-volatility.csv
python -m pytest -q
```

The 31-day calls use the exported forward as spot with zero carry and discount rate for a controlled test. MSFT and AAPL strikes equal the forward. AMZN uses $270. Seed 42, 100,000 paths per run. The [six runs](evidence/local-68.csv) include 124 and 372 steps. At 124 steps the results were as follows.

| Ticker | BSM | Local MC | MC standard error | Local PDE | PDE minus BSM | Steps outside support |
|---|---:|---:|---:|---:|---:|---:|
| AMZN | 9.5800 | 9.5370 | 0.0232 | 9.5106 | −0.0694 | 9.88% |
| MSFT | 15.4831 | 15.3713 | 0.0397 | 15.3001 | −0.1830 | 11.98% |
| AAPL | 8.6487 | 8.6456 | 0.0226 | 8.6244 | −0.0242 | 11.18% |

All six PDE prices fell within the corresponding MC interval. Each local PDE price differed from the ticket BSM by over $0.02. The largest change from doubling spatial resolution was $0.0048. Tripling time resolution moved the fine PDE by at most $0.0013. Consistent positive MC minus PDE differences merit further bias testing across seeds. The two solvers share surface interpolation and boundary assumptions, so agreement alone cannot verify calibration.

## Numerical choices and limits

The local branch of European log-Euler simulation samples the volatility coefficient at each time midpoint with the current path state. For positive integer tenors the minimum substeps per day are the integer part of 124 divided by days, limited to 1 through 4. Higher requested resolutions are honored. A fixed forward control uses a delta estimated from the initial grid. Conditional mean preservation of the simulated forward factor gives the control zero expected value. The returned standard error uses adjusted payoffs.

The independent PDE uses normalized forward calls on log-forward strikes with intrinsic initial values, fixed distant boundaries, two implicit startup half steps and Crank–Nicolson. It compares 8,001 and 16,001 nodes. The diagnostic is skipped above 3,000 time steps or a domain half-width over eight log units. This leaves a review flag.

For paths outside the shared strike range, local volatility continues flat. Stresses taper from the boundary to ±25% at 0.05 log units outside. For MSFT the stressed 124-step prices were $15.2190 and $15.3862. Neither reproduces $15.4831. The tests show sensitivity to continuation and do not isolate the full cause. No calibration targets, quotes or simulated prices were adjusted to force agreement.
