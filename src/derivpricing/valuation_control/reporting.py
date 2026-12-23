"""Formula-safe Phase 4 reports and report-section helpers."""

from __future__ import annotations

import csv
import io
from typing import Any

from derivpricing.pnl.reports import (
    run_csv as _run_csv,
)
from derivpricing.pnl.reports import (
    run_excel as _run_excel,
)
from derivpricing.pnl.reports import (
    run_json as _run_json,
)
from derivpricing.pnl.reports import (
    run_pdf as _run_pdf,
)


def _payload(run: dict[str, Any]) -> dict[str, Any]:
    value = dict(run)
    header = value.get("run", {})
    details = header if isinstance(header, dict) else {}
    return {
        **value,
        "run": details,
        "positions": details.get("results", value.get("results", ())),
        "exceptions": details.get("exceptions", value.get("exceptions", ())),
        "market_quality": details.get(
            "market_quality", value.get("market_quality", ())
        ),
        "reconciliations": details.get(
            "reconciliations", value.get("reconciliations", ())
        ),
        "adjustments": details.get("adjustments", value.get("adjustments", ())),
        "hierarchy": details.get("hierarchy", value.get("hierarchy", ())),
        "model_validation": details.get(
            "model_validation", value.get("model_validation", ())
        ),
    }


def run_json(payload: dict[str, Any]) -> bytes:
    return _run_json(_payload(payload))


def run_csv(payload: dict[str, Any]) -> bytes:
    return _run_csv(_payload(payload))


def run_xlsx(payload: dict[str, Any]) -> bytes:
    return _run_excel(_payload(payload))


def run_excel(payload: dict[str, Any]) -> bytes:
    return run_xlsx(payload)


def run_pdf(payload: dict[str, Any]) -> bytes:
    return _run_pdf(_payload(payload))


def export(payload: dict[str, Any], format: str) -> bytes:
    kind = format.lower().lstrip(".")
    exporters = {
        "json": run_json,
        "csv": run_csv,
        "xlsx": run_xlsx,
        "excel": run_xlsx,
        "pdf": run_pdf,
    }
    if kind not in exporters:
        raise ValueError(f"unsupported export format: {format}")
    return exporters[kind](payload)


def tolerance_template() -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "policy_id", "product", "underlying", "portfolio", "absolute_price",
        "absolute_money", "relative_price", "exposure_basis_points",
        "spread_multiple", "materiality", "precedence",
    ))
    writer.writerow((
        "educational-default", "*", "*", "*", 0.1, 2500, 0.02, 25, 1, 5000, 0
    ))
    return output.getvalue()
