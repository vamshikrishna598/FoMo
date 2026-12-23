# Local Volatility PDE Benchmark

An independent European local-volatility benchmark now uses a log-spot
Crank-Nicolson/Rannacher finite difference solve. It consumes a supplied local
volatility function and deterministic continuous rate/dividend curves; it does
not use SVI implied volatility as local volatility and does not clip invalid
variance.

| Validation | Error | Tolerance | Status |
|---|---:|---:|---|
| Constant local volatility versus BSM | 0.0005977825 | 0.001 | PASS |
| Time-dependent integrated variance identity | 0.0006815039 | 0.001 | PASS |
| Nested log-domain boundary sensitivity | 0.0000213827 | 0.00005 | PASS |
| SVI/Dupire CN versus Rannacher | 0.0000112623 | 0.002 | PASS |

The benchmark reports:

- left/right payoff boundary conditions;
- log-domain and strike/spot coverage;
- space/time dimensions;
- minimum grid value;
- boundary-distance sensitivity;
- invalid local-variance observations;
- CN or Rannacher scheme.

Discrete dividend jump conditions are not silently approximated; this
benchmark is restricted to compatible continuous-equivalent assumptions.
It is an optional validation path, not a replacement product engine.
