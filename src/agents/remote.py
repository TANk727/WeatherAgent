"""Agent records in Hopsworks, and the state a run starts from.

A cloud machine is empty at every start, so what the agents must remember lives
in three append-only groups besides the forecast ledger:

- `agent_state`     one snapshot per run: alerts, last report, drift breaches
- `agent_call_log`  every LLM call: prompt, response, latency, status
- `drift_log`       every drift check result and the action taken

`restore` loads the newest snapshot and the recent ledger into the local store
before a run; `flush` uploads the new rows after it. A row counts as stored only
after it was read back. Others stay pending in the local store, which a cloud
machine loses: the next run then continues from the last stored snapshot.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Callable

import pandas as pd

from src.agents.store import LEDGER_COLUMNS, Store
from src.feature_store import engineered, jobs
from src.feature_store import ingestion as ing
from src.feature_store import weather_reference as wr
from src.feature_store.schemas import BY_NAME, FeatureGroup

CITY = "karachi"
LOGS = {name: BY_NAME[name] for name in ("agent_state", "agent_call_log", "drift_log")}
KEYS = {"agent_state": "state_id", "agent_call_log": "call_id", "drift_log": "drift_id",
        "forecast_ledger": "forecast_id"}
STATE_DAYS = 7  # an older snapshot holds nothing that still matters
# Weather labels come 6 days late and performance looks at 14 scored days.
LEDGER_DAYS = 22
READ_ATTEMPTS = 3
MAX_TEXT = 8000  # characters kept of a prompt or response


def identity(*parts) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:24]


def common(now, source: str) -> dict:
    moment = pd.Timestamp(now).floor("s").isoformat()
    return {"event_time": moment, "available_at": moment, "available_at_estimated": False,
            "source": source, "data_type": "derived", "ingested_at": moment}


def to_frame(rows: list[dict], spec: FeatureGroup) -> pd.DataFrame:
    frame = wr.to_frame([{k: row[k] for k in spec.schema} for row in rows], spec)
    for name, kind in spec.schema.items():
        if kind == "string" and frame[name].isna().any():
            raise ValueError(f"{spec.name}.{name}: use an empty string, not a missing value")
        if kind in ("int", "double", "boolean"):
            frame[name] = frame[name].astype(
                {"int": "int32", "double": "float64", "boolean": bool}[kind])
    return frame


def read(group, since, sleep: Callable = time.sleep) -> list[dict]:
    for attempt in range(1, READ_ATTEMPTS + 1):
        try:
            return ing.read_remote(group, True, sleep, since=pd.Timestamp(since).to_pydatetime())
        except Exception:  # the query service fails now and then
            if attempt == READ_ATTEMPTS:
                raise
            sleep(10 * attempt)


def upload(rows: list[dict], spec: FeatureGroup, feature_store, feature_class,
           description: str, descriptions: dict, sleep: Callable = time.sleep
           ) -> tuple[list[str], int]:
    """Insert rows not stored yet. Returns (ids read back, rows inserted)."""
    key = KEYS[spec.name]
    group, existed = wr.get_or_create_group(
        feature_store, feature_class, spec, description, descriptions)
    jobs.recover(group, existed, sleep)
    # From the start of the day: a drift row keeps its id all day, so an earlier
    # run may have stored it with an earlier event_time.
    since = min(pd.Timestamp(row["event_time"]) for row in rows).floor("D")

    def stored() -> set[str]:
        return {r[key] for r in read(group, since, sleep)}

    known = stored() if existed else set()
    new = [row for row in rows if row[key] not in known]
    if new:
        options = {k: dict(v) for k, v in wr.WRITE_OPTIONS.items()}
        jobs.insert(group, to_frame(new, spec), options, sleep,
                    lambda: {r[key] for r in new} <= stored())
        known = stored()
    return [r[key] for r in rows if r[key] in known], len(new)


def flush(store: Store, feature_store, feature_class, sleep: Callable = time.sleep) -> dict:
    """Upload pending rows of every log. One failing does not stop the others."""
    done, failed = {}, []
    for name, spec in LOGS.items():
        rows = store.pending_records(name)
        if not rows:
            continue
        try:
            confirmed, done[name] = upload(
                rows, spec, feature_store, feature_class, spec.covers,
                {c: c.replace("_", " ") for c in spec.schema}, sleep)
            store.mark_records(name, confirmed)
            if len(confirmed) != len(rows):
                failed.append(f"{name}: {len(rows) - len(confirmed)} rows not verified")
        except Exception as exc:  # SDK raises many types
            failed.append(f"{name}: {type(exc).__name__}: {str(exc)[:120]}")
    if failed:
        raise ing.IngestionError("; ".join(failed))
    return done


# -- state -------------------------------------------------------------------
def snapshot(store: Store, state: dict) -> dict | None:
    """The row that lets the next machine continue, or None if a repeated run in
    the same hour changed nothing."""
    now = pd.Timestamp(state["now"])
    changes, errors = state.get("changes") or [], state.get("errors") or []
    made = state.get("report")
    last = store.last_record("agent_state")
    if (last and not changes and not errors and not made
            and pd.Timestamp(last["event_time"]).floor("h") == now.floor("h")):
        return None
    result = state.get("forecast") or {}
    evaluation = state.get("evaluation") or {}
    alerts, reports = store.alerts(), store.reports()
    history = store.drift_history()
    windows = sorted({h["window_end"] for h in history})[-2:]
    body = {
        "alerts": alerts, "report": reports[-1] if reports else None,
        "drift": [{k: h[k] for k in ("window_end", "check", "status")}
                  for h in history if h["window_end"] in windows],
        "run": {"changes": [{k: c[k] for k in ("change", "key", "severity")} for c in changes],
                "errors": errors, "gaps": evaluation.get("gaps", []),
                "stale": evaluation.get("stale", True),
                "all_clear": evaluation.get("all_clear", False)},
    }
    return {
        "state_id": identity(CITY, now.floor("s").isoformat()), "city": CITY,
        "forecast_status": result.get("status") or "unavailable",
        "active_alerts": sum(a["state"] == "active" for a in alerts.values()),
        "changes": len(changes), "errors": len(errors),
        "report_id": made["report_id"] if made else "", "state_json": json.dumps(body),
        **common(now, "agent graph")}


def restore(store: Store, feature_store, now, sleep: Callable = time.sleep) -> dict:
    """Load the newest snapshot and recent forecasts. Creates nothing. Raises if
    a group exists but cannot be read: an unknown state is not an empty one."""
    now = pd.Timestamp(now)
    out = {"snapshot": None, "forecasts": 0}
    group = engineered.existing(feature_store, LOGS["agent_state"])
    if group is not None:
        jobs.recover(group, True, sleep)  # a snapshot may still be queued
        rows = read(group, now - pd.Timedelta(days=STATE_DAYS), sleep)
        pending = store.pending_records("agent_state")
        if rows:
            newest = max(rows, key=lambda r: wr._utc(r["event_time"]))
            when = wr._utc(newest["event_time"])
            # An unsent local snapshot that is newer already holds the truth.
            if not any(pd.Timestamp(p["event_time"]) > when for p in pending):
                body = json.loads(newest["state_json"])
                store.replace_alerts(body["alerts"])
                if body["report"]:
                    store.add_report(body["report"])
                for window_end in {d["window_end"] for d in body["drift"]}:
                    store.add_drift(window_end, [
                        {"check": d["check"], "status": d["status"]}
                        for d in body["drift"] if d["window_end"] == window_end])
                store.add_records("agent_state", [_plain(newest)], "state_id", synced=True)
                out["snapshot"] = when.isoformat()
    ledger = engineered.existing(feature_store, BY_NAME["forecast_ledger"])
    if ledger is not None:
        jobs.recover(ledger, True, sleep)
        rows = [_plain({k: r[k] for k in LEDGER_COLUMNS})
                for r in read(ledger, now - pd.Timedelta(days=LEDGER_DAYS), sleep)]
        store.add_forecasts(rows)
        store.mark_synced([r["forecast_id"] for r in rows])
        out["forecasts"] = len(rows)
    return out


def _plain(row: dict) -> dict:
    """SDK row -> the types the local store writes."""
    out = {}
    for name, value in row.items():
        if hasattr(value, "tzinfo"):
            value = pd.Timestamp(wr._utc(value)).floor("s").isoformat()
        out[name] = value.item() if hasattr(value, "item") else value
    return out


# -- drift log ---------------------------------------------------------------
TYPES = {"missing": "missing data", "input": "data drift", "prediction": "prediction drift",
         "performance": "model drift"}


def _number(value) -> float:
    return float("nan") if value is None else float(value)


def drift_rows(result: dict, now) -> list[dict]:
    """One row per check, day and status: a daily record, plus every change."""
    rows = []
    for check in result["checks"]:
        kind, metric = check["check"].split(":", 1)
        rows.append({
            "drift_id": identity(CITY, result["window_end"], check["check"], check["status"]),
            "city": CITY, "window_end": result["window_end"], "metric": metric,
            "drift_type": TYPES[kind], "status": check["status"],
            "score": _number(check["value"]), "threshold": _number(check["threshold"]),
            "samples": int(check["n"]),
            "action": ("retraining recommended" if check["check"] in result["reasons"]
                       else "none"),
            "model_version": int(result["model_version"]), **common(now, "drift agent")})
    return rows
