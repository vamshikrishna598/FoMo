# Whole-expiry review · December 30, 2026

The [two archived books](volatility-audit.md) contain four tenors per stock on Dec 28 and 29. Both tests withhold the February 5 expiry. The 271 observations are quotes across two dates on seven names, not 271 independent trades. This is a development sample, not a prospective backtest.

| Model | Inside bid–ask | Pooled IV RMSE in vol points | Coverage |
|---|---:|---:|---:|
| Original SVI | 95/238 | 2.289 | 238/271 |
| SVI with estimated event | 144/238 | 1.181 | 238/271 |
| Original Heston | 67/271 | 2.970 | 271/271 |
| Regularized Heston with estimated event | 145/271 | 1.627 | 271/271 |

SVI declines 33 strikes outside common fitted support. Spread coverage uses priced quotes as denominator. Heston parameter limits dropped from 10/14 to 1/14. The remaining limit was SPY on Dec 28. Review individual results in the [dated archive](../hosted/expiry_archive.json).

## Method

- Refit after excluding the entire second-longest tenor. Use two-sided OTM midpoints and a maximum 50% relative spread for scoring. Use the snapshot's zero dividend and European exercise conventions. No target quote enters the event variance or the Heston seed.
- SVI keeps both endpoint smiles and forward carry. A single weight across strikes allocates variance above continuation of the earlier ATM variance rate to the event. Maturity order and the set of screened blends are preserved. Do not use an instantaneous jump in a continuous Dupire derivative. Local vol keeps the continuous baseline.
- Heston multiplies spot by an independent lognormal variable of mean one, with jump variance fitted using training expiries only. The regularizer weights log(kappa/2), log(theta/v0), xi and rho by 0.25 vol points. This is an explicit modeling choice. No jump applies to SPY or to NVDA outside the fitted window.
- The [December 26 calendar](https://www.simianx.ai/stories/magnificent-7-earnings-dates-results-tracker) provides estimates only. Use the first listed calendar, one hour after close. The alternative AAPL Feb 4 estimate instead of Jan 28 changes Dec 29 SVI from 1/14 to 14/14 inside. The headline retains Jan 28. Never pick the date based on held-out prices. The calendar is frozen for this exercise and requires new dated inputs for later earnings cycles.
- Across 499 training-surface slices (1,001 points per slice including checks around jumps), zero sampled vertical, butterfly or calendar failures. Largest absolute Heston call difference across the 271 strikes was below $0.00000042 versus QuantLib with independent Gaussian quadrature. Neither result guarantees future agreement with markets.

## Running and deployment

Run `python -m benchmarks.expiry_review hosted/snapshot.json snapshot-2026-12-29.json` in the project environment. This replays the two baseline and two candidate fits. QuantLib is optional for validation only. Use `python -m pytest tests/unit/test_expiry_review.py` for regression checks.

Pass `event_day` in fractional days from the snapshot to `get_svi_iv` or `MarketSnapshot.get_iv` with SVI. For Heston call `calibrate_heston(event_day=..., regularization=0.25)`. Ordinary calls retain their existing defaults.

The EOD publisher computes comparisons for the next snapshot outside Render. The web service reads the comparison in the book, or uses archived diagnostics only for an exact book fingerprint. Open Volatility → Market overview or Term structure. When no independent bracket is available, the comparison may be unavailable. Holdout reports do not override ticket prices.
