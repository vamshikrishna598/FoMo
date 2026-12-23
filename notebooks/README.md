[FoMo](../README.md) / Research notebooks

# Reproducible investigations

Use the same environment as the root quick start. Open these notebooks in VS Code with that Python kernel or install JupyterLab. Outputs are cleared for review. The examples run offline.

![Daily P&L attributed using three methods](../docs/images/plots/pnl.png)

For a quick check, change the P&L notebook’s case to `run_demo_case(3)`. The opening Greeks leave −11.68 USD unexplained. Both repricing methods recover the 149.17 USD loss.

| Topic | Notebook |
|---|---|
| Market inputs | [Build curves](market_data_curves_example.ipynb) |
| Pricing | [Run the validation catalog](phase2_model_validation_example.ipynb) |
| Risk | [Shock a synthetic portfolio](portfolio_engine_example.ipynb) |
| Attribution | [Investigate P&L](pnl_attribution_example.ipynb) |
| Independent marks | [Inspect a clean trade](01_portfolio_ipv.ipynb) · [Decompose a break](02_discrepancy_decomposition.ipynb) |
| Uncertainty | [Market uncertainty](03_market_uncertainty.ipynb) · [Model comparison](04_model_comparison.ipynb) |
| Exceptions | [Investigation](05_exception_investigation.ipynb) · [Offsetting errors](06_offsetting_discrepancies.ipynb) |
