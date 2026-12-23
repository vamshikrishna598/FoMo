# Numerical Convergence

The original audit script was rerun without changing references or tolerances.
Raw CRR still reproduces:

| Steps | Value | BSM reference | Absolute error | Original classification |
|---:|---:|---:|---:|---|
| 100 | 10.7379724708330 | 10.7623946263371 | 0.0244221555042 | FAIL |
| 1000 | 10.7599496223538 | 10.7623946263371 | 0.0024450039834 | FAIL |

These raw values are retained because fixed-step CRR is a transparent
discretization method, not an adaptive-tolerance promise.

| Implementation | Terminal steps | Error | Estimated convergence error | Classification |
|---|---:|---:|---:|---|
| Adjacent 100/101 | 101 | 0.000369294340 | n/a | PASS |
| Adjacent 1000/1001 | 1001 | 0.000028955250 | n/a | PASS |
| Adaptive adjacent Richardson | 201 | 0.000162586404 | 0.000068902645 | PASS |
| Production default BSM | n/a | 7.11e-15 | n/a | PASS |

Machine-readable evidence: `results.csv` and `results.json`. The production
recommendation is to expose raw lattice errors and use adjacent/adaptive
diagnostics rather than claim fixed raw 100/1000 meets arbitrary tolerances.
