"""SQLite persistence for complete, reproducible market snapshots."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
from pathlib import Path

import numpy as np
import pandas as pd

from .service import quote_quality_stats

ARCHIVE_MAGIC = b"FOMOJSON1:"
ARCHIVE_VERSION = 1


def _serialise(value):
    if value is None:
        return {"kind": "none"}
    if isinstance(value, pd.DataFrame):
        return {
            "kind": "dataframe",
            "table": json.loads(
                value.to_json(
                    orient="table",
                    date_unit="ns",
                    date_format="iso",
                    index=True,
                )
            ),
        }
    if isinstance(value, pd.Series):
        frame = value.rename(value.name or "value").to_frame()
        return {
            "kind": "series",
            "table": json.loads(frame.to_json(
                orient="table", date_unit="ns", date_format="iso", index=True
            )),
            "name": value.name,
        }
    if isinstance(value, np.ndarray):
        return {"kind": "ndarray", "value": value.tolist()}
    if hasattr(value, "tolist") and not isinstance(value, (dict, list, tuple)):
        return {"kind": "scalar", "value": value.tolist()}
    if isinstance(value, dict):
        return {
            "kind": "dict",
            "value": {
                str(key): _serialise(item)
                for key, item in value.items()
            },
        }
    if isinstance(value, (list, tuple)):
        return {"kind": "list", "value": [_serialise(item) for item in value]}
    if isinstance(value, (str, int, float, bool)):
        return {"kind": "scalar", "value": value}
    raise TypeError(f"Unsupported safe snapshot value: {type(value).__name__}")


def _pack(value):
    payload = {
        "version": ARCHIVE_VERSION,
        "value": _serialise(value),
    }
    return ARCHIVE_MAGIC + json.dumps(
        payload, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def _deserialise(payload):
    kind = payload.get("kind")
    if kind == "none":
        return None
    if kind == "dataframe":
        return pd.read_json(StringIO(json.dumps(payload["table"])), orient="table")
    if kind == "series":
        frame = pd.read_json(StringIO(json.dumps(payload["table"])), orient="table")
        result = frame.iloc[:, 0]
        result.name = payload.get("name")
        return result
    if kind == "ndarray":
        return np.asarray(payload["value"])
    if kind == "scalar":
        return payload.get("value")
    if kind == "dict":
        return {
            str(key): _deserialise(item)
            for key, item in payload.get("value", {}).items()
        }
    if kind == "list":
        return [_deserialise(item) for item in payload.get("value", ())]
    raise ValueError(f"Unsupported archive value kind: {kind}")


def _unpack(value):
    if value is None:
        return None
    if not isinstance(value, bytes) or not value.startswith(ARCHIVE_MAGIC):
        raise ValueError(
            "Legacy or unsupported snapshot archive serialization; "
            "automatic pickle deserialization is disabled. Export legacy rows "
            "through a reviewed migration process."
        )
    payload = json.loads(value[len(ARCHIVE_MAGIC):].decode("utf-8"))
    if payload.get("version") != ARCHIVE_VERSION:
        raise ValueError(f"Unsupported snapshot archive version: {payload.get('version')}")
    return _deserialise(payload["value"])


def _iso(value):
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return None
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _snapshot_frames(snapshot):
    clean = getattr(snapshot, "clean_option_chain", None)
    option_chain = getattr(snapshot, "option_chain", None)
    if not isinstance(clean, pd.DataFrame) and isinstance(option_chain, pd.DataFrame):
        clean = option_chain
    raw = getattr(snapshot, "raw_option_chain", None)
    if (
        raw is None
        and isinstance(option_chain, pd.DataFrame)
        and isinstance(option_chain.attrs.get("raw_option_chain"), pd.DataFrame)
    ):
        raw = option_chain.attrs["raw_option_chain"]
    vols = getattr(snapshot, "vols_df", None)
    engine = getattr(snapshot, "vol_engine", None)
    svi_params = getattr(engine, "svi_params", None)
    rates = getattr(snapshot, "rates_df", None)
    return raw, clean, vols, svi_params, rates


def _metadata(snapshot):
    resolved = {}
    getter = getattr(snapshot, "get_resolved_market_inputs", None)
    if callable(getter):
        for name, item in getter().items():
            if not isinstance(item, dict):
                continue
            value = item.get("value")
            if isinstance(value, (int, float, str, bool)) or value is None:
                resolved[name] = {"value": value, "source": item.get("source")}
    return {
        "schema_version": ARCHIVE_VERSION,
        "svi_exclusions": getattr(getattr(snapshot, "vol_engine", None), "svi_exclusions", []),
        "snapshot_id": str(getattr(snapshot, "snapshot_id", "")),
        "mode": str(getattr(snapshot, "mode", "LIVE")),
        "ticker": str(snapshot.ticker),
        "as_of": _iso(getattr(snapshot, "as_of", None)),
        "valuation_timestamp": getattr(snapshot, "valuation_timestamp", None),
        "retrieval_timestamp": _iso(getattr(snapshot, "retrieval_timestamp", None)),
        "spot": float(snapshot.spot) if snapshot.spot is not None else None,
        "dividend_yield": (
            float(snapshot.dividend_yield)
            if getattr(snapshot, "dividend_yield", None) is not None
            else None
        ),
        "data_sources": dict(getattr(snapshot, "data_sources", {}) or {}),
        "source_timestamps": dict(
            getattr(snapshot, "source_timestamps", {}) or {}
        ),
        "market_overrides": dict(getattr(snapshot, "market_overrides", {}) or {}),
        "calibration_settings": dict(
            getattr(snapshot, "calibration_settings", {}) or {}
        ),
        "data_quality_warnings": list(
            getattr(snapshot, "data_quality_warnings", ()) or ()
        ),
        "discount_curve": (
            snapshot.discount_curve.to_dict()
            if getattr(snapshot, "discount_curve", None) is not None
            else None
        ),
        "dividend_curve": (
            snapshot.dividend_curve.to_dict()
            if getattr(snapshot, "dividend_curve", None) is not None
            else None
        ),
        "sofr_anchor": getattr(snapshot, "sofr_anchor", None),
        "correlations": {
            "|".join(key): value.tolist()
            if hasattr(value, "tolist")
            else value
            for key, value in getattr(snapshot, "correlation_inputs", {}).items()
        },
        "quote_timestamps": {
            str(key): _iso(value)
            for key, value in (getattr(snapshot, "quote_timestamps", {}) or {}).items()
        },
        "resolved_market_inputs": resolved,
        "retrieval_runtime_ms": getattr(snapshot, "retrieval_runtime_ms", None),
        "calibration_runtime_ms": getattr(snapshot, "calibration_runtime_ms", None),
    }


def _fingerprint_component(value):
    if value is None:
        return b"none"
    if isinstance(value, pd.DataFrame):
        return value.to_json(
            orient="table",
            date_unit="ns",
            date_format="iso",
            double_precision=15,
            index=True,
        ).encode()
    if isinstance(value, pd.Series):
        return value.to_json(date_unit="ns", date_format="iso", double_precision=15).encode()
    if isinstance(value, (dict, list, tuple, str, int, float, bool)):
        return json.dumps(value, sort_keys=True, default=str).encode()
    return repr(value).encode()


class SnapshotArchive:
    """Append-only local archive with content deduplication."""

    def __init__(self, database):
        self.database = Path(database)
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(str(self.database))
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fingerprint TEXT NOT NULL UNIQUE,
                    ticker TEXT NOT NULL,
                    as_of TEXT,
                    archived_at TEXT NOT NULL,
                    spot REAL,
                    dividend_yield REAL,
                    metadata_json TEXT NOT NULL,
                    raw_option_chain BLOB,
                    clean_option_chain BLOB,
                    vols_frame BLOB,
                    svi_params BLOB,
                    rates_frame BLOB,
                    content_hash TEXT
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS snapshots_ticker_as_of "
                "ON snapshots(ticker, as_of)"
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(snapshots)")
            }
            if "rates_frame" not in columns:
                connection.execute("ALTER TABLE snapshots ADD COLUMN rates_frame BLOB")
            if "content_hash" not in columns:
                connection.execute("ALTER TABLE snapshots ADD COLUMN content_hash TEXT")
            connection.executescript(
                """
                CREATE TRIGGER IF NOT EXISTS snapshots_immutable_update
                BEFORE UPDATE ON snapshots
                BEGIN
                    SELECT RAISE(ABORT, 'snapshot archives are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS snapshots_immutable_delete
                BEFORE DELETE ON snapshots
                BEGIN
                    SELECT RAISE(ABORT, 'snapshot archives are immutable');
                END;
                """
            )

    @staticmethod
    def fingerprint(snapshot):
        raw, clean, vols, svi, rates = _snapshot_frames(snapshot)
        metadata = _metadata(snapshot)
        for volatile in ("retrieval_runtime_ms", "calibration_runtime_ms"):
            metadata.pop(volatile, None)
        payload = [
            _fingerprint_component(raw),
            _fingerprint_component(clean),
            _fingerprint_component(vols),
            _fingerprint_component(svi),
            _fingerprint_component(rates),
            _fingerprint_component(metadata),
        ]
        digest = sha256()
        for item in payload:
            if item is None:
                digest.update(b"none")
            else:
                digest.update(len(item).to_bytes(8, "big"))
                digest.update(item)
        return digest.hexdigest()

    def archive_snapshot(self, snapshot) -> int:
        """Save a complete snapshot and return its new or existing archive id."""
        raw, clean, vols, svi, rates = _snapshot_frames(snapshot)
        metadata = _metadata(snapshot)
        metadata["quote_quality"] = quote_quality_stats(snapshot)
        metadata_json = json.dumps(metadata, sort_keys=True, default=str)
        fingerprint = self.fingerprint(snapshot)
        packed = (
            _pack(raw),
            _pack(clean),
            _pack(vols),
            _pack(svi),
            _pack(rates),
        )
        content_hash = sha256(metadata_json.encode())
        for item in packed:
            content_hash.update(item or b"")
        content_hash_text = content_hash.hexdigest()
        archived_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO snapshots (
                    fingerprint, ticker, as_of, archived_at, spot,
                    dividend_yield, metadata_json, raw_option_chain,
                    clean_option_chain, vols_frame, svi_params, rates_frame,
                    content_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO NOTHING
                """,
                (
                    fingerprint,
                    str(snapshot.ticker).upper(),
                    metadata["as_of"],
                    archived_at,
                    metadata["spot"],
                    metadata["dividend_yield"],
                    metadata_json,
                    *packed,
                    content_hash_text,
                ),
            )
            row = connection.execute(
                "SELECT id FROM snapshots WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
            if row is None:
                raise RuntimeError(f"Snapshot archive insertion failed ({cursor.lastrowid}).")
            return int(row["id"])

    def save(self, snapshot):
        return self.archive_snapshot(snapshot)

    def store(self, snapshot):
        return self.archive_snapshot(snapshot)

    def contains(self, snapshot) -> bool:
        fingerprint = self.fingerprint(snapshot)
        with self._connect() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM snapshots WHERE fingerprint = ?", (fingerprint,)
                ).fetchone()
                is not None
            )

    def get(self, snapshot_id: int):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM snapshots WHERE id = ?", (int(snapshot_id),)
            ).fetchone()
        if row is None:
            raise KeyError(f"Archived snapshot {snapshot_id} was not found")
        result = dict(row)
        metadata_json = result.pop("metadata_json")
        if result.get("content_hash"):
            content_hash = sha256(metadata_json.encode())
            for column in (
                "raw_option_chain",
                "clean_option_chain",
                "vols_frame",
                "svi_params",
                "rates_frame",
            ):
                content_hash.update(result.get(column) or b"")
            if content_hash.hexdigest() != result["content_hash"]:
                raise ValueError("Snapshot archive integrity check failed")
        result["metadata"] = json.loads(metadata_json)
        result["raw_option_chain"] = _unpack(result["raw_option_chain"])
        result["clean_option_chain"] = _unpack(result["clean_option_chain"])
        result["vols_frame"] = _unpack(result["vols_frame"])
        result["svi_params"] = _unpack(result["svi_params"])
        result["rates_frame"] = _unpack(result["rates_frame"])
        canonical = {
            key: _fingerprint_component(value)
            for key, value in result.items()
            if key in {
                "raw_option_chain",
                "clean_option_chain",
                "vols_frame",
                "svi_params",
                "rates_frame",
            }
        }
        if "checksum" not in result:
            digest = sha256()
            digest.update(json.dumps(result["metadata"], sort_keys=True).encode())
            for key in sorted(canonical):
                digest.update(canonical[key] or b"")
            result["checksum"] = digest.hexdigest()
        return result

    def restore_snapshot(self, snapshot_id: int):
        """Restore a new immutable ARCHIVED snapshot with no live market access."""
        from derivpricing.marketdata.snapshot import MarketSnapshot
        from derivpricing.termstructures.discount_curve import DiscountCurve
        from derivpricing.termstructures.dividend_curve import DividendCurve

        record = self.get(snapshot_id)
        metadata = record["metadata"]
        if metadata.get("schema_version") != ARCHIVE_VERSION:
            raise ValueError(
                "Snapshot schema is unsupported; no implicit legacy migration is attempted"
            )
        discount_payload = metadata.get("discount_curve")
        dividend_payload = metadata.get("dividend_curve")
        if discount_payload is None or dividend_payload is None:
            raise ValueError("Archived snapshot is incomplete and cannot be restored")
        snapshot = MarketSnapshot(
            metadata["ticker"],
            spot=metadata["spot"],
            option_chain=record["clean_option_chain"],
            rate_curve=record["rates_frame"],
            dividend_curve=DividendCurve.from_dict(dividend_payload),
            discount_curve=DiscountCurve.from_dict(discount_payload),
            as_of=metadata["as_of"],
            mode="ARCHIVED",
            snapshot_id=metadata.get("snapshot_id"),
            valuation_timestamp=metadata.get("valuation_timestamp"),
            retrieval_timestamp=metadata.get("retrieval_timestamp"),
            source_timestamps=metadata.get("source_timestamps", {}),
            data_sources=metadata.get("data_sources", {}),
            calibration_settings=metadata.get("calibration_settings", {}),
            market_overrides=metadata.get("market_overrides", {}),
            correlations=metadata.get("correlations", {}),
        )
        if record["raw_option_chain"] is not None:
            snapshot.raw_option_chain = record["raw_option_chain"]
        if record["svi_params"] is not None:
            snapshot.vol_engine.svi_params = record["svi_params"]
            snapshot.vol_engine._set_svi_support(metadata.get("svi_exclusions", []))
        snapshot.archived_record_id = int(snapshot_id)
        snapshot.archive_checksum = record["checksum"]
        return snapshot

    def list(self, *, ticker=None, limit=100):
        if int(limit) < 1:
            raise ValueError("limit must be positive")
        query = (
            "SELECT id, fingerprint, ticker, as_of, archived_at, spot, dividend_yield "
            "FROM snapshots"
        )
        parameters = []
        if ticker is not None:
            query += " WHERE ticker = ?"
            parameters.append(str(ticker).upper())
        query += " ORDER BY id DESC LIMIT ?"
        parameters.append(int(limit))
        with self._connect() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def latest_eligible_snapshot(self, ticker, *, max_stale_days=None):
        """Restore the newest complete archive without consulting any live provider."""
        candidates = self.list(ticker=ticker, limit=100)
        now = pd.Timestamp.now(tz="UTC")
        errors = []
        for candidate in candidates:
            try:
                snapshot = self.restore_snapshot(int(candidate["id"]))
                valuation = pd.to_datetime(
                    snapshot.valuation_timestamp, errors="coerce", utc=True
                )
                age_days = (
                    max(float((now - valuation).total_seconds()) / 86400.0, 0.0)
                    if pd.notna(valuation)
                    else None
                )
                if (
                    max_stale_days is not None
                    and (age_days is None or age_days > float(max_stale_days))
                ):
                    errors.append(
                        f"archive {candidate['id']} exceeds max_stale_days"
                    )
                    continue
                snapshot.mode = "LAST_KNOWN_GOOD"
                snapshot.age_days = age_days
                return snapshot
            except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                errors.append(f"archive {candidate['id']}: {exc}")
        detail = f" ({'; '.join(errors[:3])})" if errors else ""
        raise ValueError(
            f"No eligible last-known-good snapshot exists for {ticker}{detail}"
        )

    restore_latest_eligible = latest_eligible_snapshot

    def count(self, ticker=None):
        query = "SELECT COUNT(*) FROM snapshots"
        parameters = []
        if ticker is not None:
            query += " WHERE ticker = ?"
            parameters.append(str(ticker).upper())
        with self._connect() as connection:
            return int(connection.execute(query, parameters).fetchone()[0])
