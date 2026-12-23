[FoMo](../../../README.md) / [Equity desk](../README.md)

# American put

An American put lets the holder sell a stock at the strike at any time through expiry. If the stock falls far enough, collecting the strike today can be worth more than waiting.

## Inputs and assumptions

Spot and strike are both 100 USD. The put has one year left, with a 3% rate, a continuous 1% dividend yield and a fixed annual volatility of 25%. The holder can exercise throughout the year.

## How the tree handles early exercise

The tree lets FoMo compare immediate exercise with the discounted value of waiting at every node. Working backward from maturity gives both choices the same market assumptions. A European formula would omit that decision.

$$
V_i=\max\{(K-S_i)^+,D_{i,i+1}\,\mathbb{E}_i^Q[V_{i+1}]\}
$$

FoMo starts with the expiry payoff and works backward, keeping the larger value at each step. To isolate what that flexibility is worth, the chart subtracts the price of a European put on the same 600-step tree.

![American minus European put value across spot prices](../../images/plots/american.png)

## Validation

At spot 100, the 4,000-step tree gives **9.001320 USD**. QuantLib’s finite-difference engine gives **9.001385 USD**, a gap of 0.000065 USD. The matched European tree gives 8.801353 USD, so early exercise adds about 20 cents.

The two engines agree on a continuous dividend yield. A large scheduled dividend changes the economics around the ex-date. For that trade, build the cash dividend and exercise schedule into the comparison.

## Reproduce the price

```python
from derivpricing.instruments.equity import AmericanOption

trade = AmericanOption(100, 365, "put")
value = trade.price_binomial(100, 0.03, 0.25, steps=4000, q=0.01)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/AmericanOption.py) · [Validation code](../../../src/derivpricing/validation/american_options.py) · [Research notes](../../evidence/05_AMERICAN_LSM_BIAS.md) · [Longstaff and Schwartz](https://people.math.ethz.ch/~hjfurrer/teaching/LongstaffSchwartzAmericanOptionsLeastSquareMonteCarlo.pdf) · [Plot code](../../../examples/guide_plots.py)
