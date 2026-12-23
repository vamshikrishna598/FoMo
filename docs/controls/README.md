[FoMo](../../README.md) / Financial controls

# Find a break that the total hides

![Residual by trade](../images/plots/close.png)

The [daily close](../../examples/daily_close.csv) includes two offsetting errors. A net residual of zero hides **4 USD** of absolute differences. Run this from the project root.

```python
from pathlib import Path
from fomo_ui.close import daily_close

result = daily_close(Path("examples/daily_close.csv").read_text())
print(result["economic_pnl"], result["economic_residual"], result["gross"])
```

Expected totals in USD are 90, 0 and 4, respectively.

## P&L across two cutoffs

For position values excluding cash balances, take all trading, contractual, financing and fee cash flows once, signed positive for receipts.

$$
P_{economic}=V_1-V_0+\sum_j CF_j,\qquad R=P_{economic}-\sum_f A_f
$$

Use archived positions and market snapshots for both cutoffs. Compare the [ledger](../../src/derivpricing/pnl/README.md) with the attribution factors. Sequential repricing allocates interactions according to factor order. Shapley averages marginal effects across orders. Both can close arithmetically while a payment is missing.

**Case 15** has a zero economic movement on the submitted records. The separate contractual check raises a missing coupon exception. **Case 17** generates opposite trade errors. Inspect both gross and net amounts. [Run the notebook](../../notebooks/pnl_attribution_example.ipynb) or [inspect the recorded results](../evidence/12_PNL_INDEPENDENCE.csv).

## Independent price verification at one cutoff

$$
B_i=q_i M_i(p_i^{control}-p_i^{desk}),\qquad B_{gross}=\sum_i |B_i|
$$

Match mark units, market time and terms before applying tolerances. Identify the source, revalue paired assumption sets and preserve any remaining unexplained difference. Two calculations from the same inputs provide limited independence.

**Case 24** produces gross breaks of $68.40 with effectively zero net discrepancy. **Case 25** lacks a reliable source. Its unavailable status prevents an unwarranted pass. The [25 synthetic cases](../evidence/13_IPV_25_CASE_VALIDATION.csv) test the logic behind exceptions. Actual verification requires external evidence.

[Run case 24](../../notebooks/06_offsetting_discrepancies.ipynb) · [Control engine](../../src/derivpricing/valuation_control/) · [Independent accounting tests](../../tests/unit/test_pnl_accounting_oracle.py)

A useful next study is to replay a locked book against independently timestamped marks. Estimate how many breaks arise from data age, model choice and contract terms separately.
