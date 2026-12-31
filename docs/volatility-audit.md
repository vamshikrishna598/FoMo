# Volatility audit · December 30, 2026

Two archived DoltHub snapshots, December 28 and 29, cover AAPL, AMZN, META, MSFT, NVDA, SPY and TSLA. Inputs are screened OTM midpoints with Treasury proxies and zero dividend yield. European-equivalent IV comparisons reuse the same conventions. They do not establish actual execution prices, early exercise accuracy or live performance.

| Check | Outcome |
|---|---|
| Engine IV versus QuantLib Black inversion | 952 marks, max absolute decimal IV error 4.71e-12 |
| Deep OTM synthetic put, spot 100, strike 70, 1 year, zero carry | Previously 3.125% recovered from 5%. Now 5%. |
| QuantLib SviSmileSection with identical parameters | 561 points, max decimal IV error 1.12e-15 rounded up |
| SVI unseen interior strikes | 178/214 within spread, 0.3745 vol points RMSE, 2.301 worst absolute error |
| SVI price bounds, vertical spreads and butterflies | 51 fitted and 703 interpolated slices passed. Five sparse expiries excluded. |
| Total variance calendar order | 69 overlapping pairs passed |
| Old chart interpolation | 11/51 failed dense butterfly tests. New chart samples SVI directly or displays marks only. |
| Legacy piecewise linear variance | 51/51 had local convexity failures. Snapshot linear pricing now uses normalized calls and blocks 21 unsafe node sets. Calendar crossings also block interpolation. |
| Terminal extrapolation, days 1–30 | 30/420 failed on META Dec 29 and are blocked. Other 390 passed. |
| Dupire versus normalized QuantLib call differences | 36 points, max absolute decimal vol error 1.80e-8 rounded up |
| Heston vs QuantLib analytic engine | 90 synthetic calls, max absolute price error below 1e-10 |
| Heston expiry holdout | Median RMSE 1.875 vol points. 10/14 fits hit a parameter bound. Investigate before relying on Heston marks. |

SVI excludes every fourth interior quote starting at index 2 in expiries with at least seven quotes for holdout testing. The separate full fit uses 1,001 points per slice in observed log-forward-moneyness ranges and 19 blends per adjacent pair. Extrapolation also checks near SVI vertices. These finite tests cannot certify global absence of arbitrage. Nonconvex midpoints do not demonstrate tradable arbitrage.

Heston uses a fixed seed and withholds the second longest expiry of each book. A bound hit flags fragility, not arbitrage. The comparison does not tune parameters on withheld data.

| Date | Symbol | Heston holdout IV RMSE (vol points) | Inside spread | Bounds hit |
|---|---|---:|---:|---|
| 2026-12-28 | AAPL | 2.334 | 21.4% | theta |
| 2026-12-28 | AMZN | 4.382 | 0.0% | theta |
| 2026-12-28 | META | 5.454 | 0.0% | theta |
| 2026-12-28 | MSFT | 4.562 | 0.0% | theta |
| 2026-12-28 | NVDA | 0.837 | 92.3% | — |
| 2026-12-28 | SPY | 1.596 | 4.8% | xi |
| 2026-12-28 | TSLA | 2.922 | 13.0% | — |
| 2026-12-29 | AAPL | 1.896 | 6.2% | — |
| 2026-12-29 | AMZN | 4.291 | 0.0% | theta |
| 2026-12-29 | META | 1.853 | 50.0% | v0, xi |
| 2026-12-29 | MSFT | 1.273 | 36.4% | v0 |
| 2026-12-29 | NVDA | 0.591 | 92.9% | — |
| 2026-12-29 | SPY | 1.354 | 0.0% | xi |
| 2026-12-29 | TSLA | 1.091 | 60.9% | kappa, xi |

## Reproduction

Use the optional validation environment with QuantLib (tested on 1.44.1). No new dependency on Render. The first file is bundled. The second came from [the Dec 29 snapshot](https://github.com/vamshikrishna598/FoMo/blob/f189b55698bd08fac66cd2dca18cb7ba55124ca4/snapshot.json). Verify the SHA-256 before reproducing the original dates.

```sh
python -m pytest tests/unit/test_vol_audit.py -s
python -m benchmarks.vol_audit hosted/snapshot.json snapshot-2026-12-29.json --heston
```

- Dec 28 · f04d0342a2480eae8a15d294f76785e1bf08c9ab80988e99caae49cff96eff24
- Dec 29 · a863294568bdc0823338612255535ab5df5e65dc1a57ececc8b56c993fd18ad3
