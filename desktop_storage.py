"""SQLite persistence for the Accu-Chek desktop application."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS = {
    "target_min": "70",
    "target_max": "180",
    "severe_low": "54",
    "severe_high": "250",
}


class SQLiteStore:
    """Persist meter sync snapshots, readings, and application settings."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sync_sessions (
                    id INTEGER PRIMARY KEY,
                    read_at TEXT NOT NULL,
                    model TEXT,
                    serial TEXT,
                    vendor_id INTEGER,
                    product_id INTEGER,
                    device_time TEXT,
                    synthetic INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS readings (
                    id INTEGER PRIMARY KEY,
                    session_id INTEGER NOT NULL
                        REFERENCES sync_sessions(id) ON DELETE CASCADE,
                    record_index INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    epoch INTEGER,
                    mg_dl REAL NOT NULL,
                    mmol_l REAL NOT NULL,
                    status INTEGER NOT NULL DEFAULT 0,
                    out_of_range TEXT
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            connection.executemany(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                DEFAULT_SETTINGS.items(),
            )

    def has_snapshots(self) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT EXISTS(SELECT 1 FROM sync_sessions)"
            ).fetchone()
            return bool(row[0])

    def save_snapshot(
        self, data: dict[str, Any], *, synthetic: bool = False
    ) -> int:
        """Save a complete sync snapshot and return its database id."""
        device = data.get("device") or {}
        records = data.get("records") or []
        read_at = data.get("read_at") or ""

        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """
                INSERT INTO sync_sessions
                    (read_at, model, serial, vendor_id, product_id,
                     device_time, synthetic)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(read_at),
                    device.get("model"),
                    device.get("serial"),
                    device.get("vendor_id"),
                    device.get("product_id"),
                    device.get("device_time"),
                    int(synthetic),
                ),
            )
            session_id = int(cursor.lastrowid)

            rows = []
            for position, record in enumerate(records):
                mg_dl = float(record.get("mg_dL", record.get("mg/dL", 0)))
                mmol_l = float(
                    record.get("mmol_L", record.get("mmol/L", mg_dl / 18))
                )
                out_of_range = record.get("out_of_range")
                rows.append(
                    (
                        session_id,
                        int(record.get("index", position)),
                        str(record.get("timestamp") or ""),
                        record.get("epoch"),
                        mg_dl,
                        mmol_l,
                        int(record.get("status") or 0),
                        (
                            json.dumps(out_of_range, ensure_ascii=False)
                            if out_of_range is not None
                            else None
                        ),
                    )
                )

            connection.executemany(
                """
                INSERT INTO readings
                    (session_id, record_index, timestamp, epoch, mg_dl,
                     mmol_l, status, out_of_range)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            return session_id

    def latest_snapshot(self) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            session = connection.execute(
                "SELECT * FROM sync_sessions ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if session is None:
                return None

            rows = connection.execute(
                """
                SELECT record_index, timestamp, epoch, mg_dl, mmol_l,
                       status, out_of_range
                FROM readings
                WHERE session_id = ?
                ORDER BY record_index, id
                """,
                (session["id"],),
            ).fetchall()

        records = []
        for row in rows:
            record: dict[str, Any] = {
                "index": row["record_index"],
                "timestamp": row["timestamp"],
                "epoch": row["epoch"],
                "mg_dL": row["mg_dl"],
                "mg/dL": row["mg_dl"],
                "mmol_L": row["mmol_l"],
                "mmol/L": row["mmol_l"],
                "status": row["status"],
            }
            if row["out_of_range"] is not None:
                record["out_of_range"] = json.loads(row["out_of_range"])
            records.append(record)

        return {
            "device": {
                "model": session["model"],
                "serial": session["serial"],
                "vendor_id": session["vendor_id"],
                "product_id": session["product_id"],
                "device_time": session["device_time"],
            },
            "read_at": session["read_at"],
            "count": len(records),
            "records": records,
            "is_synthetic": bool(session["synthetic"]),
        }

    def get_settings(self) -> dict[str, int]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT key, value FROM settings"
            ).fetchall()
        settings = dict(DEFAULT_SETTINGS)
        settings.update(
            {
                row["key"]: row["value"]
                for row in rows
                if row["key"] in DEFAULT_SETTINGS
            }
        )
        return {key: int(value) for key, value in settings.items()}

    def save_settings(self, settings: dict[str, int]) -> None:
        with closing(self._connect()) as connection, connection:
            connection.executemany(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                ((key, str(value)) for key, value in settings.items()),
            )

    def get_preference(self, key: str, default: str) -> str:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row is not None else default

    def save_preference(self, key: str, value: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
