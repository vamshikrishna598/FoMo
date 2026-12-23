[FoMo](../../../README.md) / P&L

# Explaining a 149.17 USD loss

A long call falls from 297.76 to 148.59 USD when spot drops from 100 to 95 and IV rises from 25% to 30%. The synthetic case holds expiry fixed and has no cash flows.

![Opening Greeks versus repricing](../../../docs/images/plots/pnl.png)

## Reproduce the move

```python
from derivpricing.pnl.demo import run_demo_case

r = run_demo_case(3)
print(r["economic_pnl"], r["greek"]["estimate"], r["shapley"]["factors"])
```

| Method | Explained USD | Residual USD |
|---|---:|---:|
| Opening Greeks | −137.49 | −11.68 |
| Spot first, then IV | −149.17 | 0.00 |
| Shapley | −149.17 | 0.00 |

Sequential repricing gives spot −194.99 USD and volatility +45.82 USD. Shapley averages both orders, giving −200.58 USD and +51.41 USD. The [closed-form check](../../../examples/explain_call.py) verifies the allocation with the same market assumptions.

## Reconciliation

Economic P&L equals closing value less opening value plus signed cash received. Subtract market contributions, lifecycle effects and cash once to find the residual. A zero residual can hide offsetting trade errors or an omitted payment.

## Sign conventions

- Cash `amount` is positive when received and negative when paid.
- Position quantity is signed after applying trade side.
- A withdrawal is a negative external contribution.
- `cash_view_pnl = ending NAV - starting NAV - net contributions`.
- `position_view_pnl = closing position - opening position + signed position
  cash flows`.

## Opening-Greek units

Delta multiplies currency spot movement. Portfolio vega is per unit of decimal IV.
For a move from 30% to 32%, enter `2` in the UI. It sends `0.02` to the API. Rates, dividend yields and credit spreads are
decimal changes. Gamma is the second-order spot term, vanna is the spot/vol
cross term, and volga is the second-order vol term. Theta here remains
unavailable unless explicitly reconstructed from opening-cutoff information.

[Attribution code](attribution.py) · [Trade controls](../../../docs/controls/README.md) · [Accounting tests](../../../tests/unit/test_pnl_accounting_oracle.py)
