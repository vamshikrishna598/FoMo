"""Registry and common dispatch for equity pricing-desk products."""

from importlib import import_module
from inspect import signature

from .model_registry import apply_selection

PRODUCTS = {
    "european": {
        "label": "European Option",
        "enabled": True,
        "module": "fomo_ui.european",
        "engines": ["bsm", "binomial", "mc", "pde", "fourier"],
        "multi_asset": False,
        "fields": [
            {"name": "strike", "label": "Strike", "type": "number", "required": True},
            {"name": "days", "label": "Days to expiry", "type": "number", "required": True},
            {
                "name": "option_type",
                "label": "Option type",
                "type": "select",
                "options": ["call", "put"],
            },
        ],
    },
    "american": {
        "label": "American Option",
        "enabled": True,
        "module": "fomo_ui.american",
        "engines": ["binomial", "pde", "lsm"],
        "multi_asset": False,
        "fields": [
            {"name": "strike", "label": "Strike", "type": "number", "required": True},
            {"name": "days", "label": "Days to expiry", "type": "number", "required": True},
            {
                "name": "option_type",
                "label": "Option type",
                "type": "select",
                "options": ["call", "put"],
            },
        ],
    },
    "digital": {
        "label": "Digital Option",
        "enabled": True,
        "module": "fomo_ui.digital",
        "engines": ["bsm", "mc", "spread"],
        "multi_asset": False,
        "fields": [
            {"name": "strike", "label": "Strike", "type": "number", "required": True},
            {"name": "days", "label": "Days to expiry", "type": "number", "required": True},
            {
                "name": "option_type",
                "label": "Option type",
                "type": "select",
                "options": ["call", "put"],
            },
            {
                "name": "payout_type",
                "label": "Payout type",
                "type": "select",
                "options": ["cash", "asset"],
            },
            {"name": "payout", "label": "Payout", "type": "number", "default": 1},
            {"name": "width", "label": "Replication width", "type": "number", "default": 1},
        ],
    },
    "asian": {
        "label": "Asian Option",
        "enabled": True,
        "module": "fomo_ui.asian",
        "engines": ["auto", "analytic", "mc"],
        "multi_asset": False,
        "fields": [
            {"name": "strike", "label": "Strike", "type": "number", "required": True},
            {"name": "days", "label": "Days to expiry", "type": "number", "required": True},
            {
                "name": "option_type",
                "label": "Option type",
                "type": "select",
                "options": ["call", "put"],
            },
            {
                "name": "average",
                "label": "Average",
                "type": "select",
                "options": ["arithmetic", "geometric"],
            },
            {"name": "override_spots", "label": "Spot overrides", "type": "csv_number"},
            {"name": "vols", "label": "Volatility overrides", "type": "csv_number"},
            {"name": "override_yields", "label": "Dividend yield overrides", "type": "csv_number"},
            {"name": "correlation", "label": "Correlation matrix (; rows)", "type": "matrix"},
            {"name": "fixing_days", "label": "Future fixing days", "type": "csv_int"},
            {"name": "past_fixings", "label": "Past fixings", "type": "csv_number"},
        ],
    },
    "barrier": {
        "label": "Barrier Option",
        "enabled": True,
        "module": "fomo_ui.barrier",
        "engines": ["analytic", "mc", "pde"],
        "multi_asset": False,
        "fields": [
            {"name": "strike", "label": "Strike", "type": "number", "required": True},
            {"name": "days", "label": "Days to expiry", "type": "number", "required": True},
            {
                "name": "option_type",
                "label": "Option type",
                "type": "select",
                "options": ["call", "put"],
            },
            {"name": "barrier", "label": "Barrier", "type": "number", "required": True},
            {
                "name": "barrier_type",
                "label": "Barrier type",
                "type": "select",
                "options": ["down_out", "down_in", "up_out", "up_in"],
            },
            {
                "name": "monitoring",
                "label": "Monitoring",
                "type": "select",
                "options": ["continuous", "discrete"],
            },
            {"name": "already_hit", "label": "Barrier history", "type": "tristate"},
        ],
    },
    "lookback": {
        "label": "Lookback Option",
        "enabled": True,
        "module": "fomo_ui.lookback",
        "engines": ["analytic", "mc"],
        "multi_asset": False,
        "fields": [
            {"name": "strike", "label": "Strike (blank = floating)", "type": "number"},
            {"name": "days", "label": "Days to expiry", "type": "number", "required": True},
            {
                "name": "option_type",
                "label": "Option type",
                "type": "select",
                "options": ["call", "put"],
            },
            {"name": "historical_extreme", "label": "Historical extreme", "type": "number"},
            {
                "name": "monitoring",
                "label": "Monitoring",
                "type": "select",
                "options": ["continuous", "discrete"],
            },
        ],
    },
    "basket": {
        "label": "Basket Option",
        "enabled": True,
        "module": "fomo_ui.basket",
        "engines": ["geometric", "mc"],
        "multi_asset": True,
        "fields": [
            {"name": "tickers", "label": "Tickers", "type": "csv_text", "required": True},
            {"name": "weights", "label": "Weights", "type": "csv_number", "required": True},
            {"name": "strike", "label": "Basket strike", "type": "number", "required": True},
            {"name": "days", "label": "Days to expiry", "type": "number", "required": True},
            {
                "name": "option_type",
                "label": "Option type",
                "type": "select",
                "options": ["call", "put"],
            },
            {
                "name": "average",
                "label": "Average",
                "type": "select",
                "options": ["arithmetic", "geometric"],
            },
        ],
    },
    "variance": {
        "label": "Variance Swap",
        "enabled": True,
        "module": "fomo_ui.variance_swap",
        "engines": ["fair_variance", "flat_strip"],
        "multi_asset": False,
        "fields": [
            {
                "name": "strike_vol",
                "label": "Strike volatility",
                "type": "number",
                "required": True,
            },
            {"name": "days", "label": "Days", "type": "number", "required": True},
            {"name": "observations", "label": "Observations", "type": "number", "required": True},
            {"name": "notional", "label": "Variance notional", "type": "number", "default": 1},
            {"name": "annualization", "label": "Annualization", "type": "number", "default": 252},
            {"name": "observed_prices", "label": "Observed prices", "type": "csv_number"},
            {"name": "remaining_variance", "label": "Remaining variance", "type": "number"},
            {"name": "remaining_days", "label": "Remaining days", "type": "number"},
        ],
    },
    "autocallable": {
        "label": "Autocallable",
        "enabled": True,
        "module": "fomo_ui.autocallable",
        "engines": ["mc"],
        "multi_asset": True,
        "fields": [
            {"name": "tickers", "label": "Tickers", "type": "csv_text", "required": True},
            {
                "name": "initial_spots",
                "label": "Initial fixings",
                "type": "csv_number",
                "required": False,
            },
            {
                "name": "observation_days",
                "label": "Observation days",
                "type": "csv_int",
                "default": "90,180,270,365",
                "required": True,
            },
            {
                "name": "coupon",
                "label": "Coupon per observation",
                "type": "number",
                "default": 0.02,
            },
            {"name": "coupon_barrier", "label": "Coupon barrier", "type": "number", "default": 0.8},
            {
                "name": "call_barrier",
                "label": "Autocall barrier(s)",
                "type": "csv_number",
                "default": "1.0",
            },
            {"name": "knock_in", "label": "Protection barrier", "type": "number", "default": 0.6},
            {"name": "notional", "label": "Notional", "type": "number", "default": 1000},
            {"name": "memory", "label": "Memory coupons", "type": "boolean", "default": True},
            {
                "name": "monitoring",
                "label": "Monitoring",
                "type": "select",
                "options": ["maturity", "observation", "daily"],
            },
            {"name": "already_hit", "label": "Protection breached", "type": "boolean"},
            {"name": "missed_coupons", "label": "Missed coupons", "type": "number", "default": 0},
            {"name": "override_spots", "label": "Spot overrides", "type": "csv_number"},
            {"name": "vols", "label": "Volatility overrides", "type": "csv_number"},
            {"name": "override_yields", "label": "Dividend yield overrides", "type": "csv_number"},
            {"name": "correlation", "label": "Correlation matrix (; rows)", "type": "matrix"},
        ],
    },
    "convertible": {
        "label": "Convertible Bond",
        "enabled": True,
        "module": "fomo_ui.convertible_bond",
        "engines": ["binomial"],
        "multi_asset": False,
        "fields": [
            {"name": "face", "label": "Face value", "type": "number", "default": 1000},
            {"name": "days", "label": "Days to maturity", "type": "number", "required": True},
            {"name": "coupon_rate", "label": "Coupon rate", "type": "number", "default": 0},
            {
                "name": "conversion_ratio",
                "label": "Conversion ratio",
                "type": "number",
                "required": True,
            },
            {"name": "frequency", "label": "Coupon frequency", "type": "number", "default": 2},
            {"name": "spread", "label": "Credit spread", "type": "number", "required": True},
            {
                "name": "conversion_start",
                "label": "Conversion start day",
                "type": "number",
                "default": 0,
            },
        ],
    },
}


def product_config():
    return [
        {key: value for key, value in config.items() if key != "module"} | {"id": product_id}
        for product_id, config in PRODUCTS.items()
    ]


def module_for(product_id):
    try:
        return import_module(PRODUCTS[product_id]["module"])
    except KeyError as exc:
        raise ValueError(f"Unsupported equity product: {product_id}") from exc


def ticket_model(product_id):
    module = module_for(product_id)
    return module.Ticket


def analyse(product_id, payload, snap=None, markets=None):
    module = module_for(product_id)
    payload, selection = apply_selection(product_id, payload)
    allowed = module.Ticket.model_fields
    ticket_payload = {key: value for key, value in payload.items() if key in allowed}
    _sanitize_nested_models(module, ticket_payload)
    ticket = module.Ticket.model_validate(ticket_payload)
    parameters = signature(module.analyse).parameters
    kwargs = {}
    if "snap" in parameters:
        kwargs["snap"] = snap
    if "market" in parameters and snap is not None:
        kwargs["market"] = snap
    if "markets" in parameters:
        kwargs["markets"] = markets
    result = module.analyse(ticket, **kwargs)
    result["model_selection"] = selection
    return result


def compare(product_id, payload, snap=None, markets=None):
    module = module_for(product_id)
    request_type = getattr(module, "ComparisonRequest", None)
    function = getattr(module, "comparison", None) or getattr(module, "compare", None)
    if request_type is None or function is None:
        raise ValueError(f"{PRODUCTS[product_id]['label']} has no supported comparison.")
    request_payload = dict(payload)
    ticket_payload = request_payload.get("ticket")
    selection = None
    if isinstance(ticket_payload, dict):
        ticket_payload, selection = apply_selection(product_id, ticket_payload)
        allowed = module.Ticket.model_fields
        request_payload["ticket"] = {
            key: value for key, value in ticket_payload.items() if key in allowed
        }
        _sanitize_nested_models(module, request_payload["ticket"])
    request = request_type.model_validate(request_payload)
    parameters = signature(function).parameters
    kwargs = {}
    if "snap" in parameters:
        kwargs["snap"] = snap
    if "markets" in parameters:
        kwargs["markets"] = markets
    result = function(request, **kwargs)
    if selection is not None:
        result["model_selection"] = selection
    return result


def _sanitize_nested_models(module, payload):
    for name in ("Numerical", "Overrides"):
        model = getattr(module, name, None)
        key = name.lower()
        if model is None or key not in payload or not isinstance(payload[key], dict):
            continue
        allowed = model.model_fields
        payload[key] = {field: value for field, value in payload[key].items() if field in allowed}
