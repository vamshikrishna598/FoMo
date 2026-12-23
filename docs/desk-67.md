# Desk 6.7 | SVI and local volatility regression

This release changes the calibration backend. The desk layout, styling, inputs, quote filter and pricing controls are unchanged. Restart the server from the new checkout and recalibrate to replace any prior in-memory fit. Earlier screenshots show Desk 6.6.

## December 22, 2026 replay

| Export | Quotes used / input | Expiries | Lowest sampled slice g | 31-day IV RMSE | Daily grids | Paths using flat wings |
|---|---:|---:|---:|---:|---:|---:|
| AMZN | 558 / 560 | 20 / 20 | 0.0350 | 0.621 | 724 | 66.05% |
| MSFT | 946 / 956 | 20 / 20 | 0.0251 | 0.954 | 395 | 80.84% |
| AAPL | 594 / 602 | 20 / 20 | 0.0140 | 1.352 | 542 | 71.56% |

All three passed the adaptive butterfly and calendar checks over supported ranges. A separate normalized call price check used 1,001 strikes at 21 time weights for each of 19 adjacent expiry pairs per name. No decrease in successive call slopes exceeded the 1e-8 tolerance. All daily grids through the last expiry and all 31-day grids (124 steps per stock) contained finite, positive local volatilities at 513 strikes per step.

The simulation check used 20,000 paths per name, seed 42, four steps per day and a 31-day call struck at the exported forward. Zero discounting is a test convention. The last column counts paths that crossed a support boundary at least once. Beyond the boundary the existing simulator holds local volatility flat. Successful simulation does not establish price accuracy outside quoted support.

## Error and coverage

RMSE is in volatility points, weighted equally per retained quote. The first two columns compare the same strikes and successful maturities across both builds. The final column includes the recovered maturities.

| Name | 6.6 matched | 6.7 matched | 6.7 all |
|---|---:|---:|---:|
| AMZN | 1.832 | 1.322 | 1.322 |
| MSFT | 1.051 | 1.116 | 1.175 |
| AAPL | 1.353 | 1.504 | 1.499 |

The existing filter excluded 20 isolated wide quotes. The retry recovered all 15 retained quotes at MSFT 1 day and 15 at AAPL 38 days. Shape constraints increased errors on some maturities, especially AAPL 177 days (0.73 to 3.57 points). Review the [per-expiry diagnostics](evidence/svi-67.csv) alongside the [6.6 baseline](desk-66.md).

## How calibration works

1. Try the existing Huber fit. On failure retry with an alternate seed, smooth soft L1 loss and relative objective tolerance of 1e-6. Both attempts retain the 1,500 evaluation cap.
2. Preserve the calendar floor across all overlapping accepted earlier slices. Bound the Dupire denominator g on the quoted range, the overlap with the previous slice and the short-end extension. The numerical acceptance margin is 0.01.
3. If the bound is insufficient, penalize low g in a refit with extra nodes near the smile vertex. Recheck the bound independently. If needed, reduce slope and re-estimate the variance level subject to the calendar floor. AAPL 17 days used this fallback. Reject a slice if no candidate passes. Pricing retains its original denominator checks.
4. Record retry and repair flags in the fit statistics. The interval check can conservatively reject a valid fit. It exploits convex total variance in strike log-moneyness, the slope-to-variance ratio bound under time interpolation and convexity of the slope penalty. The guard applies only to the implemented interpolation and supported ranges.

## Replay

After installing the project as described in the README, run from the repository root with the three original exports. Use the later AMZN file. No live fetch or raw chain is bundled.

```bash
python examples/validate_surface.py "FoMo-AMZN-volatility (1).csv" FoMo-MSFT-volatility.csv FoMo-AAPL-volatility.csv --output results.csv
python -m pytest -q
```

These are in-sample regression checks on three snapshots. Broader market dates, wing assumptions and out-of-sample pricing require separate validation.
