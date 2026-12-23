"""Portable, formula-safe CSV, JSON, PDF and Excel P&L exports."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from typing import Any
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


def _safe_cell(value: Any) -> Any:
    if value is None:
        return ""
    if not isinstance(value, str):
        return value
    stripped = value.lstrip()
    return "'" + value if stripped.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _json_text(value: Any) -> str:
    return json.dumps(_json_value(value), sort_keys=True, allow_nan=False)


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _json_value(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_value(item) for item in value]
    return value


def _factor_rows(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    factors = payload.get("greek", {}).get("factors", {})
    if isinstance(factors, Mapping) and factors:
        return list(factors.items())
    supplied = payload.get("factors", ())
    if isinstance(supplied, Mapping):
        return list(supplied.items())
    return [
        (
            item.get("name", item.get("factor", "")),
            item.get("contribution", item.get("value", "")),
        )
        for item in supplied or ()
        if isinstance(item, Mapping)
    ]


def _mapping_rows(values: Any, columns: tuple[str, ...]) -> list[tuple[Any, ...]]:
    if isinstance(values, Mapping):
        values = [values]
    rows: list[tuple[Any, ...]] = []
    for item in values or ():
        if isinstance(item, Mapping):
            rows.append(tuple(item.get(column, "") for column in columns))
    return rows


def _report_sections(
    payload: dict[str, Any],
) -> tuple[tuple[str, list[tuple[Any, ...]]], ...]:
    controls = payload.get("controls", {})
    control_rows = controls.get("controls", ()) if isinstance(controls, Mapping) else ()
    reconciliation = payload.get("cashflow_reconciliation", {})
    cashflow_rows = (
        reconciliation.get("rows", ()) if isinstance(reconciliation, Mapping) else ()
    )
    run = payload.get("run", {}) if isinstance(payload.get("run"), Mapping) else {}
    structured = {
        "run",
        "greek",
        "events",
        "trades",
        "positions",
        "revaluations",
        "intermediate",
        "controls",
        "cashflow_reconciliation",
        "exceptions",
        "trade_reconciliation",
        "position_reconciliation",
    }
    overview = [
        (key, value if not isinstance(value, (Mapping, list, tuple)) else _json_text(value))
        for key, value in sorted(payload.items())
        if key not in structured
    ]
    return (
        ("Overview", [("Metric", "Value"), *overview]),
        (
            "Run",
            [("Key", "Value")]
            + [(key, _json_value(value)) for key, value in run.items()],
        ),
        ("Factors", [("Factor", "Contribution"), *_factor_rows(payload)]),
        (
            "Events",
            [("Event ID", "Type", "Amount", "Quantity", "Trade ID", "Detail")]
            + [
                (
                    item.get("event_id", ""),
                    item.get("event_type", ""),
                    item.get("amount", ""),
                    item.get("quantity", ""),
                    item.get("trade_id", ""),
                    _json_text(dict(item)),
                )
                for item in payload.get("events", ())
                if isinstance(item, Mapping)
            ],
        ),
        (
            "Positions",
            [("Trade ID", "Instrument", "Ticker", "Signed Quantity", "Status", "Detail")]
            + [
                (
                    item.get("trade_id", ""),
                    item.get("instrument", ""),
                    item.get("ticker", ""),
                    item.get("signed_quantity", ""),
                    item.get("status", ""),
                    _json_text(dict(item)),
                )
                for item in payload.get("positions", ())
                if isinstance(item, Mapping)
            ],
        ),
        (
            "Trades",
            [("Trade ID", "Instrument", "Ticker", "Quantity", "Side", "Detail")]
            + [
                (
                    item.get("trade_id", ""),
                    item.get("instrument", ""),
                    item.get("ticker", ""),
                    item.get("quantity", ""),
                    item.get("side", ""),
                    _json_text(dict(item)),
                )
                for item in payload.get("trades", ())
                if isinstance(item, Mapping)
            ],
        ),
        (
            "Revaluations",
            [("Method", "Value", "Opening Value", "Estimate", "Detail")]
            + [
                (
                    item.get("method", ""),
                    item.get("value", ""),
                    item.get("opening_value", ""),
                    item.get("estimate", ""),
                    _json_text(dict(item)),
                )
                for item in payload.get("revaluations", ())
                if isinstance(item, Mapping)
            ],
        ),
        (
            "Intermediate",
            [("Method", "Detail")]
            + [
                (key, _json_text(value))
                for key, value in payload.get("intermediate", {}).items()
            ],
        ),
        (
            "Controls",
            [(
                "Control",
                "Expected",
                "Observed",
                "Net Residual",
                "Gross Residual",
                "Tolerance",
                "Status",
            )]
            + [
                (
                    item.get("control", ""),
                    item.get("expected", ""),
                    item.get("observed", ""),
                    item.get("residual", ""),
                    item.get("gross_residual", ""),
                    item.get("tolerance", ""),
                    item.get("status", ""),
                )
                for item in control_rows
                if isinstance(item, Mapping)
            ]
            + (
                [
                    (
                        "OVERALL",
                        "",
                        "",
                        controls.get("net_residual", ""),
                        controls.get("gross_residual", ""),
                        "",
                        controls.get("status", ""),
                    )
                ]
                if isinstance(controls, Mapping)
                else []
            ),
        ),
        (
            "Cashflow Reconciliation",
            [("Event ID", "Actual", "Contractual", "Net Residual", "Status", "Detail")]
            + [
                (
                    item.get("event_id", ""),
                    item.get("actual_amount", ""),
                    item.get("contractual_amount", ""),
                    item.get("residual", ""),
                    item.get("status", ""),
                    _json_text(dict(item)),
                )
                for item in cashflow_rows
                if isinstance(item, Mapping)
            ]
            + (
                [
                    (
                        "OVERALL",
                        "",
                        "",
                        reconciliation.get("net_residual", ""),
                        reconciliation.get("status", ""),
                        _json_text(reconciliation),
                    )
                ]
                if isinstance(reconciliation, Mapping)
                else []
            ),
        ),
        (
            "Trade Reconciliation",
            [("Trade ID", "Target", "Explained", "Net Residual", "Gross Residual", "Status")]
            + [
                (
                    item.get("trade_id", ""),
                    item.get("target", ""),
                    item.get("explained", ""),
                    item.get("residual", ""),
                    abs(item.get("residual", 0))
                    if isinstance(item.get("residual"), (int, float))
                    else item.get("gross_residual", ""),
                    item.get("status", ""),
                )
                for item in payload.get("trade_reconciliation", {}).get("rows", ())
                if isinstance(item, Mapping)
            ],
        ),
        (
            "Position Reconciliation",
            [("Trade ID", "Opening", "Transactions", "Closing", "Residual", "Status")]
            + [
                (
                    item.get("trade_id", ""),
                    item.get("opening_quantity", ""),
                    item.get("event_quantity", ""),
                    item.get("closing_quantity", ""),
                    item.get("residual", ""),
                    item.get("status", ""),
                )
                for item in payload.get("position_reconciliation", {}).get("rows", ())
                if isinstance(item, Mapping)
            ],
        ),
        (
            "Exceptions",
            [("Exception ID", "Status", "Trade ID", "Justification", "History", "Detail")]
            + [
                (
                    item.get("exception_id", ""),
                    item.get("status", ""),
                    item.get("trade_id", ""),
                    item.get("justification", ""),
                    _json_text(item.get("history", ())),
                    _json_text(dict(item)),
                )
                for item in payload.get("exceptions", ())
                if isinstance(item, Mapping)
            ],
        ),
        (
            "Sources",
            [("Key", "Value"), *list(run.get("market_sources", {}).items())],
        ),
    )


def run_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        _json_value(payload), indent=2, sort_keys=True, allow_nan=False
    ).encode()


def run_csv(payload: dict[str, Any]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    for name, rows in _report_sections(payload):
        writer.writerow((_safe_cell(name),))
        for row in rows:
            writer.writerow(tuple(_safe_cell(item) for item in row))
        writer.writerow(())
    return output.getvalue().encode()


def run_pdf(payload: dict[str, Any]) -> bytes:
    """Create a dependency-free, multi-page complete audit PDF."""
    lines = ["FoMo P&L Attribution"]
    for name, rows in _report_sections(payload):
        lines.append(name.upper())
        lines.extend(" | ".join(str(item) for item in row) for row in rows)
        lines.append("")

    pages = [lines[index : index + 58] for index in range(0, len(lines), 58)] or [[]]
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids ["
        + b" ".join(f"{3 + 2 * index} 0 R".encode() for index in range(len(pages)))
        + f"] /Count {len(pages)} >>".encode(),
    ]
    font_object = 3 + 2 * len(pages)
    for index, page_lines in enumerate(pages):
        commands = ["BT /F1 8 Tf 36 815 Td 10 TL"]
        for line_index, line in enumerate(page_lines):
            if line_index:
                commands.append("T*")
            cleaned = (
                str(line)
                .encode("latin-1", "replace")
                .decode("latin-1")
                .replace("\\", "\\\\")
                .replace("(", "\\(")
                .replace(")", "\\)")
            )
            commands.append(f"({cleaned}) Tj")
        commands.append("ET")
        stream = "\n".join(commands).encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] "
            f"/Resources << /Font << /F1 {font_object} 0 R >> >> "
            f"/Contents {4 + 2 * index} 0 R >>".encode()
        )
        objects.append(
            f"<< /Length {len(stream)} >>\nstream\n".encode()
            + stream
            + b"\nendstream"
        )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, item in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + item + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(output)


def run_excel(payload: dict[str, Any]) -> bytes:
    """Generate an XLSX workbook containing every Phase 3 audit section."""
    sections = _report_sections(payload)
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as book:
        book.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.sheet.main+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                for index in range(1, len(sections) + 1)
            )
            + "</Types>",
        )
        book.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>',
        )
        workbook = "<sheets>" + "".join(
            f'<sheet name="{escape(name)}" sheetId="{index}" r:id="rId{index}"/>'
            for index, (name, _) in enumerate(sections, 1)
        ) + "</sheets>"
        book.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            + workbook
            + "</workbook>",
        )
        book.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{index}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                'relationships/worksheet" '
                f'Target="worksheets/sheet{index}.xml"/>'
                for index in range(1, len(sections) + 1)
            )
            + "</Relationships>",
        )
        for index, (_, rows) in enumerate(sections, 1):
            xml_rows = []
            for row_index, row in enumerate(rows, 1):
                cells = []
                for column, value in enumerate(row, 1):
                    reference = f"{chr(64 + column)}{row_index}"
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        cells.append(f'<c r="{reference}"><v>{value}</v></c>')
                    else:
                        safe = _safe_cell(value if value is not None else "")
                        cells.append(
                            f'<c r="{reference}" t="inlineStr"><is><t>'
                            f"{escape(str(safe))}</t></is></c>"
                        )
                xml_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')
            book.writestr(
                f"xl/worksheets/sheet{index}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<sheetData>"
                + "".join(xml_rows)
                + "</sheetData></worksheet>",
            )
    return output.getvalue()
