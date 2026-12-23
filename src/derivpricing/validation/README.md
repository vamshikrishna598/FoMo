# Independent Model Validation

Production pricing remains under `derivpricing.instruments` and `analytics`.
This package contains independent benchmarks, numerical controls, fixtures and
reporting only.

## Recorded checks

[All 149 checks](../../../docs/evidence/catalog-results.csv) passed in the local run. The catalog labels 70 independent benchmarks, 35 cross-engine comparisons, 21 identities, 21 statistical tests and two regressions. Review the specific reference for each result.

```python
from collections import Counter
from derivpricing.validation.catalog import run

print(Counter(row.status for row in run()))
```

![Simulation precision on an arithmetic Asian call](../../../docs/images/plots/asian.png)

For the [three-fixing Asian call](../../../docs/equity/asian/README.md), a geometric control reduced standard error from 0.018144 to 0.000391 USD at 100,000 paths. That checks sampling precision. A wrong fixing calendar would still bias the price.

## Classification

- `independent_benchmark`: separate formula, numerical implementation or
  approved external library.
- `cross_engine_consistency`: two production methods agree.
- `financial_identity`: parity/bounds/replication identity.
- `calibration_fit`: in-sample or held-out surface fit.
- `statistical_validation`: Monte Carlo uncertainty and distribution checks.
- `regression_test`: fixed behaviour preservation.

A cross-engine or identity check alone is not independent validation.

## Product notes

Product-specific assumptions, references and limitations are under
[`docs/`](docs/):

- European, American, Digital
- Asian, Barrier, Lookback
- Basket, Variance Swap
- Autocallable, Convertible
- Volatility / calibration models

## Result contract

Every run returns `ValidationResult` with production/reference values, error,
tolerance, benchmark method, numerical resolution, seed, runtime, status and
timestamp. Missing dependencies are `UNAVAILABLE`, not `PASS`.

## Run groups

Validation functions are registered with `ValidationRunner`, allowing fast,
extended, Monte Carlo, QuantLib, live-market and performance suites to be run
independently. The package emits JSON and CSV for UI and release reporting.

## Fixture levels

- **fast (default)**: deterministic, bounded runtime. Each suite exposes
  `run_validations()` with no arguments for catalog and UI registration.
- **extended**: call focused validators directly with wider strike/expiry grids,
  additional calibration observations, tighter tolerances, or holdout slices.
- **Monte Carlo**: focused validators accept `paths`, `steps`, `seed` and
  confidence/standard-error controls; the fast level uses reduced counts.
- **QuantLib / live / unavailable**: optional external engines and market data
  return `UNAVAILABLE` when absent. QuantLib checks are cross-engine controls,
  not substitutes for independent identities.
