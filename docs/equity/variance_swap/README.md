[FoMo](../../../README.md) / [Equity desk](../README.md)

# Variance swap

A variance swap pays the difference between realized variance and an agreed variance strike. Because volatility enters squared, a move from 25% to 30% produces 275 squared volatility points.

## Inputs and assumptions

The one-year swap has a 25% volatility strike, 252 return observations and a notional of 100 USD per squared point. Spot is 100 USD, the rate is 4% and dividends are zero. We generate option premiums at a fixed 30% volatility so the theoretical variance is known.

## How FoMo estimates fair variance

Out-of-the-money puts and calls capture different parts of the return distribution. FoMo weights their premiums by inverse squared strike and integrates across strikes to estimate fair variance. It subtracts the squared contractual strike, scales the difference by the notional and discounts the result.

$$
PV=e^{-rT}\,10^4 N_{var}\left(K_{fair,var}-K_{vol}^2\right)
$$

The factor 10,000 converts decimal variance to squared volatility points. At 30% realized volatility the swap pays 27,500 USD at maturity. The chart shows that settlement amount before discounting.

![Variance swap payout versus annualized realized volatility](../../images/plots/variance_swap.png)

## Validation

The synthetic strip returns **0.090000354** versus 0.090000000 analytically. The corresponding prices are **26,422.05 USD** and **26,421.71 USD**. The 34-cent difference comes from numerical integration over a finite strike grid.

The strip targets continuous variance. A contract with 252 daily returns can settle differently, especially around jumps. The synthetic strip also omits market skew. Use actual option quotes and review wing coverage before treating the result as a market mark.

## Reproduce the price

```python
from derivpricing.instruments.equity import VarianceSwap

trade = VarianceSwap(0.25, 365, 252, notional=100)
forward, strikes, premiums = trade.flat_strip(100, 0.04, 0.30)
variance = trade.strip_variance(forward, 0.04, strikes, premiums)
print(round(trade.price(variance, 0.04), 2))  # 26422.05 USD
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/variance_swap.py) · [Validation code](../../../src/derivpricing/validation/path_products.py) · [Research notes](../../../src/derivpricing/validation/docs/variance_swap.md) · [Plot code](../../../examples/guide_plots.py)
