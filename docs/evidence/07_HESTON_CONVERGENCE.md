# Heston Monte Carlo Convergence

## Reproduction

The Phase 2B 25/50 annualized-step cases and tolerances were preserved.
The production scheme is identified as full-truncation Euler variance with
log-Euler spot dynamics and correlated Gaussian increments.

| Annualized steps | Error | Tolerance | Classification |
|---:|---:|---:|---|
| 25 | 0.1530214038 | 0.0861692243 | FAIL: discretization |
| 50 | 0.0897230440 | 0.08410363699 | FAIL: discretization |
| 100 | 0.0334645388 | 0.0821387654 | PASS |
| 250 | 0.0185216116 | 0.0813070617 | PASS |
| 500 | 0.0002670210 | 0.0811823422 | PASS |

Negative variance proposal frequencies decline from 5.76% at 25 steps to
0.85% at 500 steps. Terminal discounted stock martingale ratios remain within
four standard errors, so the failures are time-discretization bias rather than
a martingale-defect finding.

## Decision

A quadratic-exponential replacement was not introduced. The existing
full-truncation scheme is adequate at production daily resolution and remains
available for coarse educational convergence experiments. New diagnostics
expose:

- scheme name;
- actual time steps;
- annualized requested resolution;
- negative-variance proposal frequency;
- terminal-stock martingale and standard error;
- coarse-resolution warnings.

Feller enforcement remains optional and calibration reports continue to expose
the margin and constrained/unconstrained treatment.

Machine evidence: `phase5a_results.csv` and `phase5a_results.json`.
