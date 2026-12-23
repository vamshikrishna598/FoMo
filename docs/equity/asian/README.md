[FoMo](../../../README.md) / [Equity desk](../README.md)

# Arithmetic Asian call

An Asian call pays the amount by which the average stock price exceeds the strike. Averaging gives a single late rally less influence over the payout.

## Inputs and assumptions

Spot and strike are both 100 USD. We give equal weight to the prices on days 30, 60 and 90, with payment on day 90. The rate is 4%, annual volatility is fixed at 25% and the stock pays no dividends.

## How FoMo prices the average

The arithmetic mean of lognormal prices has no simple lognormal formula. The geometric mean does, and the two averages tend to move together. FoMo simulates both on the same paths and replaces the simulated geometric contribution with its known value to reduce noise.

$$
A=(S_{30}+S_{60}+S_{90})/3,\qquad H=(A-K)^+
$$

FoMo discounts the adjusted average payoff. Across 100,000 paths, the geometric control cuts the standard error from 0.018144 to 0.000391 USD.

![Monte Carlo standard errors with and without a geometric control](../../images/plots/asian.png)

## Validation

FoMo estimates **3.880280 USD** for the arithmetic call. A separate numerical integration over the first two fixings, with the final payoff priced conditionally, gives **3.879450 USD**. The difference is 2.12 simulation standard errors. QuantLib and FoMo also agree on the geometric control at 3.815940 USD.

The QuantLib comparison checks the control only. For a seasoned trade, include the known prices and their original weights. Restarting the average at today’s spot would change the claim.

## Reproduce the price

```python
from derivpricing.instruments.equity import AsianOption

trade = AsianOption(100, 90, "call", fixing_days=(30, 60, 90))
value = trade.price(100, 0.04, 0.25, seed=42)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/asian.py) · [Validation code](../../../src/derivpricing/validation/path_products.py) · [Research notes](../../../src/derivpricing/validation/docs/asian.md) · [Plot code](../../../examples/guide_plots.py)
