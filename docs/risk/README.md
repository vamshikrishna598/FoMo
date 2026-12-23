[FoMo](../../README.md) / Risk

# What changes when the market moves?

The [portfolio example](../../notebooks/portfolio_engine_example.ipynb) freezes one synthetic market, values one long call and applies separate spot and volatility shocks. A relative spot shock of −0.10 moves 100 to 90. A volatility shock of +0.05 adds five volatility points.

$$
V=\sum_i q_i M_i p_i,\quad \Delta V=V(x+\Delta x)-V(x)
$$

Use signed quantity $q_i$, multiplier $M_i$ and unit price $p_i$. Apply the position scale once. Compare the direct repricing with a local Greek expansion. Large shocks, early redemption and discontinuous payoffs can dominate the residual.

![Repricing a call against its opening delta](../images/plots/risk.png)

**Frozen-volatility check** — For a 30-day call struck at 100, a drop from 100 to 95 loses 194.99 USD on 100 shares. Opening delta predicts a 263.78 USD loss. The 68.79 USD difference includes curvature and higher-order exposure.

```python
from derivpricing.instruments.equity import EuropeanOption

call = EuropeanOption(100, 30, "call")
market = dict(rate=0.04, vol=0.25, q=0.01)
change = call.price_bsm(95, **market) - call.price_bsm(100, **market)
print(round(100 * change, 2))
```

Unlike the notebook above, this check changes only spot and fixes volatility at 25%.

1. [Freeze positions and markets](../../src/derivpricing/portfolio/valuation.py). Confirm the order of names in each correlation matrix.
2. [Bump inputs](../../src/derivpricing/risk/greeks.py). Compare common random numbers and alternate bump sizes before interpreting a noisy gamma.
3. [Revalue the scenario](../../src/derivpricing/risk/scenarios.py). Hold the valuation date fixed for a pure market shock.
4. [Check aggregation](../../tests/unit/test_portfolio_risk.py). Equal opposite positions should offset. Duplicating a position should double monetary exposure.

A historical loss distribution requires a defensible return sample. Inspect [tail metrics](../../src/derivpricing/risk/metrics.py) separately from hypothetical stress tests. A useful extension is to compare fixed-correlation hedges with stressed dependence on held-out dates.
