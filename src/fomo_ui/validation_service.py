"""Read-only Phase 2 independent validation service for FoMo."""

from __future__ import annotations

import json
from hashlib import sha256
from time import perf_counter
from typing import Any

from derivpricing.validation.catalog import discover, run
from derivpricing.validation.reporting import summary


class ModelValidationService:
    def catalog(self) -> dict[str, Any]:
        return {"scopes": [{"id": name, "module": module} for name, module in discover().items()]}

    def run(
        self,
        *,
        scopes: list[str] | None = None,
        instrument: str | None = None,
        fast_only: bool = True,
        ticket: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        started = perf_counter()
        rows = run(scopes, instrument=instrument, fast_only=fast_only)
        payload = [row.to_dict() for row in rows]
        request = {
            "scopes": scopes,
            "instrument": instrument,
            "fast_only": fast_only,
            "ticket": ticket or {},
        }
        return {
            "results": payload,
            "summary": summary(rows),
            "runtime_ms": (perf_counter() - started) * 1000.0,
            "input_hash": sha256(
                json.dumps(request, sort_keys=True, default=str).encode()
            ).hexdigest(),
            "ticket": ticket or {},
        }
