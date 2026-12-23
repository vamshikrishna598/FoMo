"""Central model selection and model-information registry."""

MODEL_SELECTION = {
    "european": {
        "quick": ("bsm", "svi", "Analytical BSM is fastest and separates market IV."),
        "standard": ("bsm", "svi", "Listed European mark with calibrated SVI IV."),
        "validation": ("mc", "svi", "Monte Carlo validation against the same SVI IV."),
    },
    "american": {
        "quick": ("binomial", "svi", "CRR is a fast early-exercise approximation."),
        "standard": ("binomial", "svi", "CRR supports continuous early exercise."),
        "validation": ("pde", "svi", "PDE provides an independent grid benchmark."),
    },
    "digital": {
        "quick": ("bsm", "svi", "Closed-form binary valuation."),
        "standard": ("bsm", "svi", "Analytical digital BSM is the native method."),
        "validation": ("mc", "svi", "Monte Carlo checks the analytical probability."),
    },
    "asian": {
        "quick": ("analytic", "svi", "Geometric analytical pricing when applicable."),
        "standard": ("auto", "svi", "Analytic geometric or control-variate MC arithmetic."),
        "validation": ("mc", "svi", "Independent controlled/regular Monte Carlo."),
    },
    "barrier": {
        "quick": ("analytic", "svi", "Continuous analytical barrier model."),
        "standard": ("analytic", "svi", "Analytical continuous monitoring."),
        "validation": ("mc", "svi", "Brownian-bridge Monte Carlo monitoring check."),
    },
    "lookback": {
        "quick": ("analytic", "svi", "Continuous analytical lookback model."),
        "standard": ("analytic", "svi", "Continuous extreme model with historical state."),
        "validation": ("mc", "svi", "Bridge-corrected Monte Carlo extreme benchmark."),
    },
    "basket": {
        "quick": ("geometric", "svi", "Fast geometric basket benchmark."),
        "standard": ("mc", "svi", "Correlated control-variate Monte Carlo."),
        "validation": ("mc", "svi", "Geometric and arithmetic consistency checks."),
    },
    "variance": {
        "quick": ("fair_variance", "svi", "Fast discrete GBM fair variance."),
        "standard": ("flat_strip", "svi", "Option-strip replication is the product convention."),
        "validation": ("fair_variance", "svi", "Independent flat-vol analytical benchmark."),
    },
    "autocallable": {
        "quick": ("mc", "svi", "Vectorized Monte Carlo quick preview."),
        "standard": ("mc", "svi", "Vectorized correlated GBM lifecycle simulation."),
        "validation": ("mc", "svi", "Seeded higher-path sampling validation."),
    },
    "convertible": {
        "quick": ("binomial", "svi", "Coarse tree preview."),
        "standard": ("binomial", "svi", "Existing Tsiveriotis-Fernandes convertible tree."),
        "validation": ("binomial", "svi", "Tree convergence comparison."),
    },
}

MODEL_INFORMATION = {
    "bsm": {
        "name": "Black-Scholes-Merton",
        "formulation": "European discounted expected payoff under lognormal risk-neutral GBM.",
        "assumptions": ["Continuous carry", "Constant selected IV", "European exercise"],
        "limitations": [
            "Not a dynamic implied-volatility model",
            "No jumps or stochastic variance",
        ],
        "source": "src/derivpricing/instruments/equity/EuropeanOption.py",
        "tests": "tests/unit/test_market_integration.py",
    },
    "binomial": {
        "name": "CRR / convertible tree",
        "formulation": "Risk-neutral lattice with time/backward induction.",
        "assumptions": ["Discrete-time recombining states", "Compatible continuous carry"],
        "limitations": ["Grid-discretization error", "Conversion/early-exercise tree conventions"],
        "source": "src/derivpricing/instruments/equity/AmericanOption.py",
        "tests": "src/fomo_ui/test_products_basic.py",
    },
    "pde": {
        "name": "Finite-difference PDE",
        "formulation": "Backward parabolic valuation PDE with Crank-Nicolson/PSOR solvers.",
        "assumptions": ["Flat local diffusion for the selected IV", "Rectangular numerical grid"],
        "limitations": ["Grid truncation and convergence sensitivity"],
        "source": "src/derivpricing/instruments/equity/AmericanOption.py",
        "tests": "src/fomo_ui/test_products_basic.py",
    },
    "mc": {
        "name": "Monte Carlo",
        "formulation": "Risk-neutral path sampling and discounted payoff aggregation.",
        "assumptions": ["Declared dynamics", "Declared monitoring convention", "Fixed seed"],
        "limitations": ["Sampling error", "Path discretization for path-dependent products"],
        "source": "src/derivpricing/instruments/equity/",
        "tests": "src/fomo_ui/test_products_path.py",
    },
    "lsm": {
        "name": "Longstaff-Schwartz Monte Carlo",
        "formulation": "Regression-based continuation value and independent valuation paths.",
        "assumptions": ["Quadratic exercise policy", "Flat GBM inputs"],
        "limitations": ["Policy regression bias", "No scheduled cash dividends"],
        "source": "src/derivpricing/instruments/equity/AmericanOption.py",
        "tests": "src/fomo_ui/test_products_basic.py",
    },
    "heston": {
        "name": "Heston stochastic volatility",
        "formulation": "Affine stochastic-variance dynamics and Fourier integration.",
        "assumptions": ["Calibrated Heston parameters", "No jumps"],
        "limitations": ["Calibration identifiability and integration accuracy"],
        "source": "src/derivpricing/analytics/implied_vol.py",
        "tests": "tests/unit/test_market_integration.py",
    },
}


def select_model(product_id, mode="standard"):
    try:
        engine, vol_model, reason = MODEL_SELECTION[product_id][mode]
    except KeyError as exc:
        raise ValueError(f"Unknown product selection mode: {product_id}/{mode}") from exc
    return {
        "mode": mode,
        "engine": engine,
        "vol_model": vol_model,
        "reason": reason,
        "model_information": MODEL_INFORMATION.get(
            engine,
            MODEL_INFORMATION.get(vol_model, {}),
        ),
    }


def apply_selection(product_id, payload):
    payload = dict(payload)
    mode = payload.pop("selection_mode", "standard")
    if mode == "manual":
        engine = payload.get("engine")
        vol_model = payload.get("vol_model")
        return payload, {
            "mode": "manual",
            "engine": engine,
            "vol_model": vol_model,
            "reason": "User-selected compatible engine and volatility model.",
            "model_information": MODEL_INFORMATION.get(engine, {}),
        }
    selection = select_model(product_id, mode)
    payload["engine"] = selection["engine"]
    payload["vol_model"] = selection["vol_model"]
    return payload, selection
