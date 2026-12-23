[FoMo](../README.md) / Repository guide

# Following a trade through FoMo

Start with one result. The [30-day European call](equity/european/README.md) prices at 9.222590 USD. Change the grid resolution and watch how the errors move.

![Call payoff and convergence](images/plots/european.png)

Run `python examples/guide_plots.py` with the development dependencies to rebuild the charts. The [recorded validation catalog](evidence/catalog-results.csv) contains 149 passing checks. Each row identifies the reference and type of test.

| Question | Where to look |
|---|---|
| Which prices and curves are available? | [Market data](../src/derivpricing/marketdata/) and [term structures](../src/derivpricing/termstructures/) |
| How is volatility represented? | [Surface methodology](volatility/README.md) and [inversion code](../src/derivpricing/analytics/implied_vol.py) |
| How does each contract settle? | [Ten product notes](equity/README.md) |
| What could the position lose? | [Risk workflow](risk/README.md) and [portfolio API](../src/derivpricing/portfolio/) |
| Where did a discrepancy arise? | [P&L and valuation controls](controls/README.md) |
| How do I reproduce a result? | [Examples](../examples/) and [notebooks](../notebooks/README.md) |

## Verification notes

The [test suite](../tests/) includes pricing identities, synthetic portfolios, event reconciliation and fault injection. Browser-facing API tests live alongside the [FastAPI application](../src/fomo_ui/). The [extended checks](../phase2b_validation/) supply reference code and synthetic fixtures used by the tests and benchmarks.

The [evidence folder](evidence/) contains selected original runs. Tolerances and time grids apply to the stated experiments. Local checks on this edition used Linux and Python 3.12. The wider [CI matrix](../.github/workflows/ci.yml) is configured for 3.10 through 3.14. Inspect actual workflow outcomes before claiming support on each version.

The test run emitted rate-extrapolation and dependency warnings. Live data availability, historic reconstruction without an archive, and hosted multi-user behavior are outside this verification. The sample files do not include raw vendor captures, local account databases, development caches or historical audit dumps.
