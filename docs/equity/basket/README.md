[FoMo](../../../README.md) / [Equity desk](../README.md)

# Two-stock basket call

A basket call pays when the combined value of several stocks exceeds the strike at expiry. A gain on one stock can offset a loss on another.

## Inputs and assumptions

Two stocks start at 100 USD each and carry equal weight. The strike is 100 USD and expiry is in 90 days. We assume a 4% rate, no dividends, fixed annual volatilities of 20% and 30%, and return correlation of 0.5.

## How FoMo models the two stocks together

FoMo draws both terminal stock prices together and applies the strike to their arithmetic average. This keeps the correlation assumption explicit. A geometric basket with a known analytic value serves as a control to reduce simulation noise.

$$
H=\max(0,0.5S_{1,T}+0.5S_{2,T}-K)
$$

FoMo discounts the average payoff. The chart varies only correlation to show how much the price depends on the stocks moving together.

![Basket call price as return correlation rises](../../images/plots/basket.png)

## Validation

At correlation 0.5, 100,000 paths give **4.802888 USD**. A separate integration conditions on the first stock and prices the second stock’s contribution analytically. It gives **4.801575 USD**, about 1.52 simulation standard errors away.

The agreement tests the arithmetic under one dependence model. Reducing correlation to −0.5 lowers the price to 3.136676 USD. A stale correlation estimate can therefore matter more than the numerical error.

## Reproduce the price

```python
from derivpricing.instruments.equity import BasketOption

trade = BasketOption(100, 90, "call", (0.5, 0.5))
value = trade.price([100, 100], 0.04, [0.2, 0.3], [[1, 0.5], [0.5, 1]], seed=42)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/basket.py) · [Validation code](../../../src/derivpricing/validation/path_products.py) · [Research notes](../../../src/derivpricing/validation/docs/basket.md) · [Plot code](../../../examples/guide_plots.py)
