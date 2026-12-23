[FoMo](../../../README.md) / Market data

# From spot to a forward price

A synthetic spot of 100 USD and a 90-day discount factor of 0.992630 imply a forward of **100.742469 USD** with no dividends.

![Forward curve for the demo snapshot](../../../docs/images/plots/carry.png)

## Cash dividends and discounting

Subtract the present value of cash dividends before dividing by the discount factor. Under continuous yield, use the corresponding prepaid forward instead.

$$
F_T = (S_0-PV_{div})/D(T)
$$

```python
from derivpricing.marketdata.resolution import create_demo_snapshot

market = create_demo_snapshot("DEMO")
print(market.get_forward(90), market.get_discount_factor(90))
assert abs(market.get_forward(90) * market.get_discount_factor(90) - 100) < 1e-8
```

## Validation and limits

The product recovers spot to within 0.00000001 USD in this zero-dividend fixture. Live Treasury par yields are a discounting proxy. Dividend forecasts and stale quotes can shift forwards and the inferred smile.

[Sources and curve equations](curves.md) · [Curve tests](../../../tests/unit/test_market_curves.py) · [Snapshot code](snapshot.py)
