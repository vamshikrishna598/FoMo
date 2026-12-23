"""JSON-safe conversion helpers for portfolio payloads."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from math import isfinite
from pathlib import Path
from typing import Any


def json_safe(value: Any, label: str = "value") -> Any:
    """Return a deterministic value accepted by ``json.dumps``."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError(f"{label} must be finite")
        return value
    if is_dataclass(value):
        return json_safe(asdict(value), label)
    if hasattr(value, "item") and not hasattr(value, "tolist"):
        try:
            return json_safe(value.item(), label)
        except (TypeError, ValueError, OverflowError):
            pass
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): json_safe(item, f"{label}.{key}")
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [json_safe(item, label) for item in value]
    if hasattr(value, "tolist"):
        return json_safe(value.tolist(), label)
    if hasattr(value, "value") and isinstance(getattr(value, "value", None), str):
        return value.value
    raise TypeError(f"{label} is not JSON serializable: {type(value).__name__}")


def freeze(value: Any) -> Any:
    """Recursively make mappings/lists hashable for position keys."""
    if isinstance(value, dict):
        return tuple(sorted((str(key), freeze(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(freeze(item) for item in value))
    return value
