# FoMo | Front Office and Middle Office

I built FoMo to price equity derivatives, fit volatility surfaces and explain daily portfolio P&L.

My work covered the Python library design, payoff functions, volatility interpolation, SVI fitting, Heston calibration and full-revaluation P&L logic. Development and testing began locally before the first public release.

| [Equity derivatives](docs/equity/README.md) | [Volatility](docs/volatility/README.md) | [P&L attribution](src/derivpricing/pnl/README.md) |
|---|---|---|
| Black–Scholes, binomial trees, finite differences and Monte Carlo | Implied volatility, SVI smiles, term structure and Heston calibration | Opening Greeks, sequential repricing and Shapley attribution |
| [![European call payoff](docs/images/pricing-611.png)](docs/images/pricing-611.png) | [![Fitted smile and market quotes](docs/images/vol-611.png)](docs/images/vol-611.png) | [![P&L by market driver](docs/images/pnl-611.png)](docs/images/pnl-611.png) |

[Dashboard](docs/images/home-611.png) · Screenshots use synthetic data. Select an image to enlarge it.

## How much of a loss do the Greeks explain?

In **P&L Attribution → Synthetic demo → Case 3**, the stock falls from &#36;100 to &#36;95 while implied volatility rises from 25% to 30%. With time to expiry held constant, the long call loses **&#36;149.17**. Opening Greeks explain &#36;137.49. Full repricing captures the remaining &#36;11.68.

## Run locally

Use Python 3.12 in a virtual environment. From the repository root, run

```sh
python -m pip install -e ".[ui,dev,validation]"
python start_fomo.py
```

**API documentation** — Append `/docs` (Swagger UI), `/redoc` (ReDoc) or `/openapi.json` (OpenAPI schema) to the local address printed at startup.

## Validation and limits

Run [`python examples/explain_call.py`](examples/explain_call.py) offline to check the example against a separate Black–Scholes calculation. Both use the same assumptions. Independent price verification requires a separate market quote.

```sh
python -m pytest
python -m ruff check .
python examples/convergence.py
```

[Validation notebooks](notebooks/README.md) · [Heston convergence](docs/evidence/07_HESTON_CONVERGENCE.md) · [Local volatility benchmarks](docs/evidence/local-68.csv)

FoMo is a single-user research tool. Yahoo Finance data may be delayed. Listed American options can carry an early exercise premium. Trade uploads support scenarios, and the [daily close CSV](examples/daily_close.csv) reconciles supplied amounts. Historical repricing requires archived positions, market snapshots and trade events.

## AI-assisted development

AI tools in VS Code helped with SVI starting values, simulation routines and additional attribution methods. ChatGPT generated the dashboard from my design and assisted with backend integration, numerical comparisons, optimization, tests and documentation.

[Code guide](docs/README.md) · [Desk guide](UI_UPDATE.md) · [MIT license](LICENSE) · [Inter license](src/fomo_ui/static/fonts/inter-OFL.txt) · [DM Sans license](src/fomo_ui/static/fonts/dm-sans-OFL.txt)
