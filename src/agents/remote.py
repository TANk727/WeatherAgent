"""Agent records in Hopsworks, and the state a run starts from.

A cloud machine is empty at every start, so what the agents must remember lives
in append-only groups besides the forecast ledger:

- `agent_state`      a snapshot whenever something that matters changed: alerts,
                     last report, drift breaches, errors
- `agent_call_log`   every LLM call: prompt, response, latency, status
- `drift_log`        every drift check result and the action taken
- `forecast_scores`  forecasts scored once their reference value is published

`restore` loads them before a run; `flush` uploads the new rows after it. A row
counts as stored only after it was read back. Rows that could not be uploaded
stay pending; the outbox file carries them to the next machine.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Callable

import pandas as pd

from src.agents.store import LEDGER_COLUMNS, Store
from src.feature_store import engineered, jobs
from src.feature_store import ingestion as ing
from src.feature_store import weather_reference as wr
from src.feature_store.schemas import BY_NAME, FeatureGroup
from src.forecasting.inference import OUTPUTS

CITY = "karachi"
LOGS = {name: BY_NAME[name] for name in
        ("agent_state", "agent_call_log", "drift_log", "forecast_scores")}
KEYS = {"agent_state": "state_id", "agent_call_log": "call_id", "drift_log": "drift_id",
        "forecast_scores": "forecast_id", "forecast_ledger": "forecast_id"}
HOUR_ROWS = 24 * len(OUTPUTS)
MAX_STATE_AGE = pd.Timedelta(hours=24)
# Save again before a stored alert would lapse, even if a few runs are missed.
EXPIRY_MARGIN = pd.Timedelta(hours=6)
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
def _body(store: Store, state: dict) -> dict:
    reports, history = store.reports(), store.drift_history()
    windows = sorted({h["window_end"] for h in history})[-2:]
    evaluation = state.get("evaluation") or {}
    changes = state.get("changes") or []
    return {
        "alerts": store.alerts(), "report": reports[-1] if reports else None,
        "drift": [{k: h[k] for k in ("window_end", "check", "status")}
                  for h in history if h["window_end"] in windows],
        "training": store.last_record("training"),
        "run": {"changes": [{k: c[k] for k in ("change", "key", "severity")} for c in changes],
                "errors": state.get("errors") or [], "gaps": evaluation.get("gaps", []),
                "stale": evaluation.get("stale", True),
                "all_clear": evaluation.get("all_clear", False)},
    }


def _same_alerts(old: dict, new: dict, now: pd.Timestamp) -> bool:
    """Would the next run decide the same from either? The hour an alert ends
    moves with every forecast; that matters only if the stored one ends earlier
    than it should, or later than the new one."""
    if old.keys() != new.keys():
        return False
    for key, b in new.items():
        a = old[key]
        if any(a.get(k) != b.get(k) for k in
               ("state", "severity", "first_issued", "last_notified", "delivery_id")):
            return False
        if b["state"] == "active":
            was, is_now = pd.Timestamp(a["expires_at"]), pd.Timestamp(b["expires_at"])
            if is_now < was or (is_now > was and was < now + EXPIRY_MARGIN):
                return False
    return True


def snapshot(store: Store, state: dict) -> dict | None:
    """The row that lets the next machine continue, or None if the last one
    still says everything that matters (each upload costs a Spark job)."""
    now = pd.Timestamp(state["now"])
    changes, errors = state.get("changes") or [], state.get("errors") or []
    made = state.get("report")
    body = _body(store, state)
    last = store.last_record("agent_state")
    if last and not changes and not errors and not made:
        old = json.loads(last["state_json"])
        if (now - pd.Timestamp(last["event_time"]) < MAX_STATE_AGE
                and old["drift"] == body["drift"]
                and old.get("training") == body["training"]
                and _same_alerts(old["alerts"], body["alerts"], now)):
            return None
    result = state.get("forecast") or {}
    return {
        "state_id": identity(CITY, now.floor("s").isoformat()), "city": CITY,
        "forecast_status": result.get("status") or "unavailable",
        "active_alerts": sum(a["state"] == "active" for a in body["alerts"].values()),
        "changes": len(changes), "errors": len(errors),
        "report_id": made["report_id"] if made else "", "state_json": json.dumps(body),
        **common(now, "agent graph")}


def restore(store: Store, feature_store, now, sleep: Callable = time.sleep) -> dict:
    """Load the newest snapshot, recent forecasts and scores. Creates nothing.
    Raises if a group exists but cannot be read: an unknown state is not an
    empty one."""
    now = pd.Timestamp(now)
    out = {"snapshot": None, "forecasts": 0, "scores": 0}

    def rows_of(spec: FeatureGroup, days: int) -> list[dict]:
        group = engineered.existing(feature_store, spec)
        if group is None:
            return []
        jobs.recover(group, True, sleep)  # rows may still be queued
        return [_plain({k: r[k] for k in spec.schema})
                for r in read(group, now - pd.Timedelta(days=days), sleep)]

    snapshots = rows_of(LOGS["agent_state"], STATE_DAYS)
    store.add_records("agent_state", snapshots, "state_id", synced=True)
    store.mark_records("agent_state", [r["state_id"] for r in snapshots])
    # The newest of all, stored or not yet uploaded, holds the truth.
    if newest := store.last_record("agent_state"):
        body = json.loads(newest["state_json"])
        store.replace_alerts(body["alerts"])
        if body["report"]:
            store.add_report(body["report"])
        for window_end in {d["window_end"] for d in body["drift"]}:
            store.add_drift(window_end, [
                {"check": d["check"], "status": d["status"]}
                for d in body["drift"] if d["window_end"] == window_end])
        if training := body.get("training"):
            store.add_records("training", [training], "training_id", synced=True)
        out["snapshot"] = newest["event_time"]
    forecasts = rows_of(BY_NAME["forecast_ledger"], LEDGER_DAYS)
    store.add_forecasts(forecasts)
    store.mark_synced([r["forecast_id"] for r in forecasts])
    scores = rows_of(LOGS["forecast_scores"], LEDGER_DAYS)
    store.add_records("forecast_scores", scores, "forecast_id", synced=True)
    store.mark_records("forecast_scores", [r["forecast_id"] for r in scores])
    return {**out, "forecasts": len(forecasts), "scores": len(scores)}


def hour_complete(store: Store, now) -> bool:
    """True if this hour's run already finished: the ledger is uploaded last, so
    a full hour there with nothing left to send means every agent has run."""
    hour = pd.Timestamp(now).floor("h").isoformat()
    done = len(store.ledger("event_time = ? AND synced = 1", (hour,)))
    return done == HOUR_ROWS and not has_pending(store)


# -- outbox: rows that could not be uploaded, for the next machine -------------
def has_pending(store: Store) -> bool:
    return bool(store.pending()) or any(store.pending_records(name) for name in LOGS)


def export_outbox(store: Store, path: Path) -> int:
    """Write unsent rows to `path`. An existing file is always rewritten, so
    rows that were sent meanwhile are not carried on."""
    rows = {"forecast_ledger": store.pending(),
            **{name: store.pending_records(name) for name in LOGS}}
    count = sum(map(len, rows.values()))
    if count or path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")  # never leave half a file
        part.write_text(json.dumps(rows), encoding="utf-8")
        part.replace(path)
    return count


def import_outbox(store: Store, path: Path) -> int:
    if not path.exists():
        return 0
    rows = json.loads(path.read_text(encoding="utf-8"))
    store.add_forecasts(rows["forecast_ledger"])
    for name in LOGS:
        store.add_records(name, rows.get(name, []), KEYS[name])
    return sum(map(len, rows.values()))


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


def drift_rows(result: dict, now, action: str = "none") -> list[dict]:
    """One row per check, day, status and action: a daily record, plus every
    change. `action` applies to the checks that called for it."""
    rows = []
    for check in result["checks"]:
        kind, metric = check["check"].split(":", 1)
        taken = action if check["check"] in result["reasons"] else "none"
        parts = (CITY, result["window_end"], check["check"], check["status"])
        rows.append({
            "drift_id": identity(*parts, *([] if taken == "none" else [taken])),
            "city": CITY, "window_end": result["window_end"], "metric": metric,
            "drift_type": TYPES[kind], "status": check["status"],
            "score": _number(check["value"]), "threshold": _number(check["threshold"]),
            "samples": int(check["n"]),
            "action": taken,
            "model_version": int(result["model_version"]), **common(now, "drift agent")})
    return rows
