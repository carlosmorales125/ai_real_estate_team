"""SQLite cache for RentCast and FRED responses, with freshness rules and call counters."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TABLES = ("listings", "rent_estimates", "value_estimates", "property_records", "market_stats", "rates")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Cache:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)  # flow steps run in worker threads
        self.db.row_factory = sqlite3.Row
        for table in TABLES:
            self.db.execute(
                f"CREATE TABLE IF NOT EXISTS {table} ("
                " key TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, params TEXT, json TEXT NOT NULL,"
                " list_price REAL)"
            )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS api_calls ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, service TEXT NOT NULL,"
            " endpoint TEXT NOT NULL, run_id TEXT)"
        )
        self.db.commit()

    # ---- responses -------------------------------------------------------
    def get(
        self, table: str, key: str, max_age: timedelta | None = None, list_price: float | None = None
    ) -> tuple[Any, datetime] | None:
        row = self.db.execute(f"SELECT * FROM {table} WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        fetched = datetime.fromisoformat(row["fetched_at"])
        if max_age is not None and utcnow() - fetched > max_age:
            return None
        if list_price is not None and row["list_price"] is not None and float(row["list_price"]) != float(list_price):
            return None
        return json.loads(row["json"]), fetched

    def put(self, table: str, key: str, data: Any, params: dict | None = None, list_price: float | None = None) -> datetime:
        now = utcnow()
        self.db.execute(
            f"INSERT OR REPLACE INTO {table} (key, fetched_at, params, json, list_price) VALUES (?, ?, ?, ?, ?)",
            (key, now.isoformat(), json.dumps(params or {}, sort_keys=True), json.dumps(data), list_price),
        )
        self.db.commit()
        return now

    # ---- call counters ---------------------------------------------------
    def record_call(self, service: str, endpoint: str, run_id: str | None) -> None:
        self.db.execute(
            "INSERT INTO api_calls (ts, service, endpoint, run_id) VALUES (?, ?, ?, ?)",
            (utcnow().isoformat(), service, endpoint, run_id),
        )
        self.db.commit()

    def calls_this_month(self, service: str, now: datetime | None = None) -> int:
        now = now or utcnow()
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        row = self.db.execute(
            "SELECT COUNT(*) AS n FROM api_calls WHERE service = ? AND ts >= ?", (service, start)
        ).fetchone()
        return int(row["n"])

    def calls_for_run(self, service: str, run_id: str) -> int:
        row = self.db.execute(
            "SELECT COUNT(*) AS n FROM api_calls WHERE service = ? AND run_id = ?", (service, run_id)
        ).fetchone()
        return int(row["n"])

    def calls_by_endpoint(self, service: str, run_id: str) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT endpoint, COUNT(*) AS n FROM api_calls WHERE service = ? AND run_id = ? GROUP BY endpoint",
            (service, run_id),
        ).fetchall()
        return {r["endpoint"]: int(r["n"]) for r in rows}
