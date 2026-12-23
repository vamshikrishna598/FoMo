[FoMo](../../../README.md) / [Equity desk](../README.md)

# Convertible bond

A convertible bond pays interest and lets the holder exchange the bond for shares. As the stock rises, conversion becomes more attractive than continuing to collect coupons.

## Inputs and assumptions

The two-year bond has 1,000 USD face value, a 3% annual coupon paid twice a year and a conversion ratio of ten shares. The stock trades at 95 USD with fixed 25% annual volatility and no dividends. We assume a 4% rate, a 150 basis point credit spread, no issuer call and no holder put.

## How FoMo values debt and conversion

FoMo uses a Tsiveriotis–Fernandes tree because the holder chooses between debt and equity at eligible dates. It discounts the cash component at the risk-free rate plus a credit spread, the equity component at the risk-free rate, and compares holding with conversion.

$$
V=V_{cash}+V_{equity},\qquad V_{conversion}=10S
$$

Converting today gives ten shares worth 950 USD. The chart shows how the value of keeping the bond changes as the issuer’s credit spread rises.

![Convertible bond price at different issuer credit spreads](../../images/plots/convertible_bond.png)

## Validation

At 150 basis points, the 1,000-step price of **1,109.638826 USD** exceeds both immediate conversion and the 951.874216 USD debt floor. Doubling the grid gives **1,109.643614 USD**, a change of less than half a cent.

These checks test bounds and numerical stability. A constant spread can be especially misleading in distress, when the stock falls as credit risk rises. A market comparison also needs matching conversion dates and call terms.

## Reproduce the price

```python
from derivpricing.instruments.equity import ConvertibleBond

trade = ConvertibleBond(1000, 730, 0.03, 10)
value = trade.price(95, 0.04, 0.25, spread=0.015)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/convertible_bond.py) · [Validation code](../../../src/derivpricing/validation/convertible.py) · [Research notes](../../../src/derivpricing/validation/docs/convertible.md) · [Plot code](../../../examples/guide_plots.py)
