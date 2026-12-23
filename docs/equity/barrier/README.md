[FoMo](../../../README.md) / [Equity desk](../README.md)

# Down-and-out call

A down-and-out call pays the gain above the strike at expiry only if the stock stays above a lower barrier. One touch cancels the option, even if the stock later recovers.

## Inputs and assumptions

Spot and strike are both 100 USD. The barrier is 90 USD, monitored continuously for 90 days, with no prior breach or rebate. We use a 4% rate, a fixed annual volatility of 25% and no dividends.

## How FoMo accounts for a barrier touch

With continuous monitoring and constant volatility, the analytic formula accounts for the chance of touching the barrier between observations. A simulation that inspects only closing prices can miss those touches and overvalue the option.

$$
H=(S_T-K)^+\,\mathbf{1}_{\{\min_{0\leq t\leq T}S_t>B\}}
$$

For a cross-check, FoMo also prices the matching knock-in. It activates on the same touch that cancels the knock-out.

![Knock-in and knock-out prices compared with a vanilla call](../../images/plots/barrier.png)

## Validation

At spot 100, the analytic price is **5.191184479 USD** in both FoMo and QuantLib. The knock-in is worth 0.240097 USD. Adding both claims recovers the vanilla call value of 5.431281 USD to six decimals.

A daily-close barrier can survive an intraday touch. Use the contractual observation schedule for that trade. For an existing position, confirm the breach history before interpreting the price.

## Reproduce the price

```python
from derivpricing.instruments.equity import BarrierOption

trade = BarrierOption(100, 90, "call", 90, "down_out")
value = trade.price_analytic(100, 0.04, 0.25)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/barrier.py) · [Validation code](../../../src/derivpricing/validation/path_products.py) · [Research notes](../../../src/derivpricing/validation/docs/barrier.md) · [Plot code](../../../examples/guide_plots.py)
