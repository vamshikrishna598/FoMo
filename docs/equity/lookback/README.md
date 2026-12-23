[FoMo](../../../README.md) / [Equity desk](../README.md)

# Fixed-strike lookback call

A fixed-strike lookback call pays the amount by which the highest recorded stock price exceeds the strike. The holder keeps the benefit of a rally even if the stock later falls.

## Inputs and assumptions

Spot, strike and the highest price so far are each 100 USD. Monitoring is continuous with 90 days remaining. We assume a 4% rate, a fixed annual volatility of 25% and no dividends.

## How FoMo values the running high

For continuous monitoring under constant volatility, the distribution of the running maximum gives a direct price. It also gives us a way to measure how much a discrete simulation misses between time steps.

$$
H=\left(\max_{0\leq t\leq T} S_t-K\right)^+
$$

FoMo discounts the expected payoff using the high already recorded and the possible future highs. The chart varies the recorded high while holding spot fixed.

![Fixed-strike call value against the highest price observed so far](../../images/plots/lookback.png)

## Validation

With the high still at 100, FoMo and QuantLib both return **10.747144 USD**. A 30-step simulation with 100,000 paths gives 9.359264 USD when it observes only grid points. Sampling the intervening maxima with a Brownian bridge raises that estimate to 10.708787 USD, about 1.42 standard errors from the analytic value.

If the contract records only daily closes, a bridge would count highs the holder cannot claim. Use the actual fixing calendar and recorded high instead.

## Reproduce the price

```python
from derivpricing.instruments.equity import LookbackOption

trade = LookbackOption(100, 90, "call")
value = trade.price_analytic(100, 0.04, 0.25)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/lookback.py) · [Validation code](../../../src/derivpricing/validation/path_products.py) · [Research notes](../../../src/derivpricing/validation/docs/lookback.md) · [Plot code](../../../examples/guide_plots.py)
