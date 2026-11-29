"""SQLite storage (plain sqlite3). All timestamps are stored as UTC ISO strings."""

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.models import Plan, VehicleStatus

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    measured_at TEXT, fetched_at TEXT NOT NULL, source TEXT NOT NULL,
    soc REAL, lat REAL, lon REAL, json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY, root_id TEXT NOT NULL, parent_id TEXT,
    version INTEGER NOT NULL, status TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS plans_root ON plans(root_id);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, root_id TEXT NOT NULL, role TEXT NOT NULL,
    text TEXT NOT NULL, plan_id TEXT, proposed_plan_id TEXT, created_at TEXT NOT NULL,
    input_tokens INTEGER, output_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS live_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id TEXT NOT NULL, checked_at TEXT NOT NULL,
    km REAL, actual_soc REAL, predicted_soc REAL, deviation REAL, lat REAL, lon REAL, json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS budget (day TEXT NOT NULL, counter TEXT NOT NULL, count INTEGER NOT NULL,
    PRIMARY KEY (day, counter));
CREATE TABLE IF NOT EXISTS recent_destinations (name TEXT PRIMARY KEY, lat REAL, lon REAL, used_at TEXT NOT NULL);
"""


def utcnow() -> datetime:
    return datetime.now(UTC)


class Database:
    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall()
            self._conn.commit()
            return rows

    # ---- snapshots ----

    def add_snapshot(self, status: VehicleStatus) -> int:
        loc = status.location
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO snapshots (measured_at, fetched_at, source, soc, lat, lon, json) VALUES (?,?,?,?,?,?,?)",
                (
                    _iso(status.measured_at),
                    _iso(status.fetched_at or utcnow()),
                    status.source,
                    status.soc_percent,
                    loc.lat if loc else None,
                    loc.lon if loc else None,
                    status.model_dump_json(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def latest_snapshot(self, source: str | None = None) -> VehicleStatus | None:
        sql = "SELECT json FROM snapshots"
        params: tuple[Any, ...] = ()
        if source:
            sql += " WHERE source = ?"
            params = (source,)
        rows = self.execute(sql + " ORDER BY id DESC LIMIT 1", params)
        return VehicleStatus.model_validate_json(rows[0]["json"]) if rows else None

    # ---- plans ----

    def save_plan(self, plan: Plan) -> None:
        self.execute(
            "INSERT OR REPLACE INTO plans (id, root_id, parent_id, version, status, active, created_at, json)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                plan.id,
                plan.root_id,
                plan.parent_id,
                plan.version,
                plan.status,
                int(plan.active),
                _iso(plan.created_at),
                plan.model_dump_json(),
            ),
        )

    def get_plan(self, plan_id: str) -> Plan | None:
        rows = self.execute("SELECT json FROM plans WHERE id = ?", (plan_id,))
        return Plan.model_validate_json(rows[0]["json"]) if rows else None

    def next_version(self, root_id: str) -> int:
        rows = self.execute("SELECT MAX(version) AS v FROM plans WHERE root_id = ?", (root_id,))
        return int(rows[0]["v"] or 0) + 1

    def active_plans(self) -> list[Plan]:
        rows = self.execute("SELECT json FROM plans WHERE active = 1 AND status = 'current'")
        return [Plan.model_validate_json(r["json"]) for r in rows]

    # ---- conversation ----

    def add_message(
        self,
        root_id: str,
        role: str,
        text: str,
        plan_id: str | None = None,
        proposed_plan_id: str | None = None,
        usage: tuple[int, int] | None = None,
    ) -> None:
        self.execute(
            "INSERT INTO messages (root_id, role, text, plan_id, proposed_plan_id, created_at,"
            " input_tokens, output_tokens) VALUES (?,?,?,?,?,?,?,?)",
            (root_id, role, text, plan_id, proposed_plan_id, _iso(utcnow()), *(usage or (None, None))),
        )

    def messages(self, root_id: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT role, text, plan_id, proposed_plan_id, created_at FROM messages WHERE root_id = ?"
            " ORDER BY id DESC LIMIT ?",
            (root_id, limit),
        )
        return [dict(r) for r in reversed(rows)]

    # ---- live checks ----

    def add_live_check(self, plan_id: str, data: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO live_checks (plan_id, checked_at, km, actual_soc, predicted_soc, deviation, lat, lon, json)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (
                plan_id,
                _iso(utcnow()),
                data.get("km_along_route"),
                data.get("actual_soc_percent"),
                data.get("predicted_soc_percent"),
                data.get("deviation_percent"),
                data.get("lat"),
                data.get("lon"),
                json.dumps(data, default=str),
            ),
        )

    def latest_live_check(self, plan_id: str) -> dict[str, Any] | None:
        rows = self.execute("SELECT json FROM live_checks WHERE plan_id = ? ORDER BY id DESC LIMIT 1", (plan_id,))
        return json.loads(rows[0]["json"]) if rows else None

    # ---- cache and budget ----

    def cache_get(self, key: str) -> Any | None:
        rows = self.execute("SELECT value, expires_at FROM cache WHERE key = ?", (key,))
        if not rows or rows[0]["expires_at"] < _iso(utcnow()):
            return None
        return json.loads(rows[0]["value"])

    def cache_set(self, key: str, value: Any, ttl_s: int) -> None:
        self.execute(
            "INSERT OR REPLACE INTO cache (key, value, expires_at) VALUES (?,?,?)",
            (key, json.dumps(value, default=str), _iso(utcnow() + timedelta(seconds=ttl_s))),
        )

    def budget_increment(self, counter: str) -> int:
        day = utcnow().date().isoformat()
        self.execute(
            "INSERT INTO budget (day, counter, count) VALUES (?,?,1)"
            " ON CONFLICT(day, counter) DO UPDATE SET count = count + 1",
            (day, counter),
        )
        return self.budget_count(counter)

    def budget_count(self, counter: str) -> int:
        rows = self.execute(
            "SELECT count FROM budget WHERE day = ? AND counter = ?", (utcnow().date().isoformat(), counter)
        )
        return int(rows[0]["count"]) if rows else 0

    # ---- recent destinations ----

    def touch_destination(self, name: str, lat: float, lon: float) -> None:
        self.execute(
            "INSERT OR REPLACE INTO recent_destinations (name, lat, lon, used_at) VALUES (?,?,?,?)",
            (name, lat, lon, _iso(utcnow())),
        )

    def recent_destinations(self, limit: int = 5) -> list[dict[str, Any]]:
        rows = self.execute("SELECT name, lat, lon FROM recent_destinations ORDER BY used_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # ---- retention ----

    def purge(self, snapshot_days: int, plan_days: int) -> None:
        now = utcnow()
        self.execute("DELETE FROM snapshots WHERE fetched_at < ?", (_iso(now - timedelta(days=snapshot_days)),))
        self.execute("DELETE FROM live_checks WHERE checked_at < ?", (_iso(now - timedelta(days=snapshot_days)),))
        old = _iso(now - timedelta(days=plan_days))
        self.execute("DELETE FROM plans WHERE created_at < ? AND active = 0", (old,))
        self.execute("DELETE FROM messages WHERE created_at < ?", (old,))
        self.execute("DELETE FROM cache WHERE expires_at < ?", (_iso(now),))


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()
