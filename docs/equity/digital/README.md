[FoMo](../../../README.md) / [Equity desk](../README.md)

# Cash digital call

A cash digital call pays a fixed amount if the stock finishes above the strike. Finishing one cent above the strike earns the same payment as finishing ten dollars above it.

## Inputs and assumptions

The payment is 1 USD if the stock finishes strictly above 100 USD in 90 days. Spot is 100 USD. We assume a 4% rate, a fixed annual volatility of 25% and no dividends.

## How FoMo prices the probability of payment

Under Black–Scholes, the risk-neutral probability of finishing above the strike is available directly. Multiplying by the discount factor avoids the sampling error of counting simulated paths near the trigger.

$$
V=e^{-rT}\mathbb{E}^Q[\mathbf{1}_{\{S_T>K\}}]=e^{-rT}\Phi(d_2)
$$

The value moves smoothly with spot while time remains. At expiry, the payment jumps from zero to one dollar as the stock crosses the strike.

![Digital price before expiry and the step payoff at expiry](../../images/plots/digital.png)

## Validation

At spot 100, FoMo and QuantLib’s cash-or-nothing engine both give **0.501957845 USD**. Adding the complementary put gives 0.990185466 USD, the present value of one dollar. Under continuous prices the chance of landing exactly on the strike is zero.

Near expiry the hedge can change sharply even when the price matches. A flat volatility also ignores the slope of the market smile. Check nearby call spreads before using the model value as a trading mark.

## Reproduce the price

```python
from derivpricing.instruments.equity import DigitalOption

trade = DigitalOption(100, 90, "call", "cash", 1.0)
value = trade.price_bsm(100, 0.04, 0.25)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/digital.py) · [Validation code](../../../src/derivpricing/validation/digital_options.py) · [Research notes](../../../src/derivpricing/validation/docs/digital.md) · [Plot code](../../../examples/guide_plots.py)
