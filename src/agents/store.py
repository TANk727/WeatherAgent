"""Local durable state for the agents (SQLite, one file, ignored by Git).

The forecast ledger is append-only: a forecast_id that is already stored is
never rewritten, so repeating a run cannot duplicate or alter a forecast.
Every write is one transaction, so an interrupted run leaves nothing half done.
`synced` is the outbox for the remote copy: 0 until the row was read back.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

LEDGER_COLUMNS = (
    "forecast_id", "city", "model_name", "model_version", "bundle_version", "model_family",
    "metric", "horizon_h", "target_time", "predicted", "unit", "status",
    "event_time", "available_at", "available_at_estimated", "source", "data_type",
    "ingested_at",
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS ledger (
    {", ".join(LEDGER_COLUMNS)}, synced INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (forecast_id));
CREATE TABLE IF NOT EXISTS scores (
    forecast_id PRIMARY KEY, metric, horizon_h, target_time, predicted, actual, error,
    actual_source, scored_at);
CREATE TABLE IF NOT EXISTS alerts (key PRIMARY KEY, record);
CREATE TABLE IF NOT EXISTS reports (report_id PRIMARY KEY, created_at, record);
CREATE TABLE IF NOT EXISTS events (
    agent, action, status, latency_ms, error_type, error_message, event_time);
CREATE TABLE IF NOT EXISTS records (kind, id, event_time, record,
    synced INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (kind, id));
CREATE TABLE IF NOT EXISTS drift (window_end, check_name, record,
    PRIMARY KEY (window_end, check_name));
"""


class Store:
    def __init__(self, path: Path | str = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=30)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def transaction(self):
        with self.db:
            yield self.db

    # -- ledger -------------------------------------------------------------
    def add_forecasts(self, rows: list[dict]) -> dict:
        """Insert new rows only. `differs` counts stored values left unchanged
        although this run computed something else for the same identity."""
        inserted = existing = differs = 0
        marks = ", ".join("?" * len(LEDGER_COLUMNS))
        with self.db:
            for row in rows:
                done = self.db.execute(
                    f"INSERT OR IGNORE INTO ledger ({', '.join(LEDGER_COLUMNS)}) VALUES ({marks})",
                    [row[c] for c in LEDGER_COLUMNS])
                if done.rowcount:
                    inserted += 1
                    continue
                existing += 1
                old = self.db.execute("SELECT predicted FROM ledger WHERE forecast_id = ?",
                                      (row["forecast_id"],)).fetchone()[0]
                differs += abs(old - row["predicted"]) > 1e-6
        return {"inserted": inserted, "already_stored": existing, "differs": differs}

    def ledger(self, where: str = "1", values: tuple = ()) -> list[dict]:
        query = f"SELECT * FROM ledger WHERE {where} ORDER BY event_time, metric, horizon_h"
        return [dict(r) for r in self.db.execute(query, values)]

    def pending(self) -> list[dict]:
        return self.ledger("synced = 0")

    def mark_synced(self, ids: list[str]) -> None:
        with self.db:
            self.db.executemany("UPDATE ledger SET synced = 1 WHERE forecast_id = ?",
                                [(i,) for i in ids])

    # -- scores -------------------------------------------------------------
    def add_scores(self, rows: list[dict]) -> int:
        with self.db:
            return sum(self.db.execute(
                "INSERT OR IGNORE INTO scores VALUES (:forecast_id, :metric, :horizon_h, "
                ":target_time, :predicted, :actual, :error, :actual_source, :scored_at)",
                row).rowcount for row in rows)

    def scores(self, since: str = "") -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM scores WHERE target_time >= ? ORDER BY target_time", (since,))]

    # -- alerts, reports, events, drift --------------------------------------
    def alerts(self) -> dict[str, dict]:
        return {r["key"]: json.loads(r["record"])
                for r in self.db.execute("SELECT * FROM alerts")}

    def save_alerts(self, records: dict[str, dict]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO alerts VALUES (?, ?)",
                [(k, json.dumps(v)) for k, v in records.items()])

    def replace_alerts(self, records: dict[str, dict]) -> None:
        with self.db:
            self.db.execute("DELETE FROM alerts")
            self.db.executemany("INSERT INTO alerts VALUES (?, ?)",
                                [(k, json.dumps(v)) for k, v in records.items()])

    # -- rows of the remote logs (append-only, with their own outbox) ---------
    def add_records(self, kind: str, rows: list[dict], key: str, synced: bool = False) -> int:
        with self.db:
            return sum(self.db.execute(
                "INSERT OR IGNORE INTO records VALUES (?, ?, ?, ?, ?)",
                (kind, row[key], row["event_time"], json.dumps(row), int(synced))).rowcount
                for row in rows)

    def pending_records(self, kind: str) -> list[dict]:
        return [json.loads(r["record"]) for r in self.db.execute(
            "SELECT record FROM records WHERE kind = ? AND synced = 0 ORDER BY event_time",
            (kind,))]

    def last_record(self, kind: str) -> dict | None:
        row = self.db.execute("SELECT record FROM records WHERE kind = ? "
                              "ORDER BY event_time DESC LIMIT 1", (kind,)).fetchone()
        return json.loads(row["record"]) if row else None

    def mark_records(self, kind: str, ids: list[str]) -> None:
        with self.db:
            self.db.executemany("UPDATE records SET synced = 1 WHERE kind = ? AND id = ?",
                                [(kind, i) for i in ids])

    def add_report(self, report: dict) -> bool:
        with self.db:
            return bool(self.db.execute(
                "INSERT OR IGNORE INTO reports VALUES (?, ?, ?)",
                (report["report_id"], report["created_at"], json.dumps(report))).rowcount)

    def reports(self) -> list[dict]:
        return [json.loads(r["record"]) for r in self.db.execute(
            "SELECT record FROM reports ORDER BY created_at")]

    def add_event(self, event: dict) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO events VALUES (:agent, :action, :status, :latency_ms, "
                ":error_type, :error_message, :event_time)", event)

    def events(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM events ORDER BY rowid")]

    def add_drift(self, window_end: str, checks: list[dict]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO drift VALUES (?, ?, ?)",
                [(window_end, c["check"], json.dumps(c)) for c in checks])

    def drift_history(self) -> list[dict]:
        return [{"window_end": r["window_end"], **json.loads(r["record"])} for r in
                self.db.execute("SELECT * FROM drift ORDER BY window_end, check_name")]
