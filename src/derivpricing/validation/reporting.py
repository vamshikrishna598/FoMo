"""JSON/CSV validation export without UI dependencies."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from collections.abc import Iterable
from typing import Any

from .schema import ValidationResult


def as_json(results: Iterable[ValidationResult]) -> bytes:
    return json.dumps(
        [result.to_dict() for result in results],
        indent=2,
        sort_keys=True,
        allow_nan=False,
        default=str,
    ).encode()


def as_csv(results: Iterable[ValidationResult]) -> bytes:
    rows = [result.to_dict() for result in results]
    if not rows:
        return b""
    fields = tuple(rows[0])
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                key: json.dumps(value, sort_keys=True)
                if isinstance(value, (dict, list, tuple))
                else value
                for key, value in row.items()
            }
        )
    return output.getvalue().encode()


def summary(results: Iterable[ValidationResult]) -> dict[str, Any]:
    rows = list(results)
    counts = Counter(result.status for result in rows)
    return {
        "total": len(rows),
        "counts": dict(sorted(counts.items())),
        "passed": counts.get("PASS", 0),
        "failed": counts.get("FAIL", 0),
        "review": counts.get("REVIEW", 0),
        "unavailable": counts.get("UNAVAILABLE", 0),
        "not_applicable": counts.get("NOT_APPLICABLE", 0),
    }
