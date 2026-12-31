"""One JSON file with everything the dashboard shows, read from Hopsworks.

The hourly workflow publishes it, so the public dashboard needs no key. It is
public: it holds forecasts, alerts, reports, LLM calls, drift checks and scores,
and nothing else. A part that cannot be read keeps its last published value and
the time of that value.
"""

from __future__ import annotations

import json

import pandas as pd

from src.agents import remote, scoring
from src.config import Settings, redact
from src.feature_store import engineered
from src.feature_store.schemas import BY_NAME

FORMAT = 1
DAYS = {"forecast_ledger": 2, "agent_state": 8, "agent_call_log": 8, "drift_log": 22,
        "forecast_scores": 22}
PARTS = {"forecast_ledger": ("forecast", "runs"), "agent_state": ("states",),
         "agent_call_log": ("calls",), "drift_log": ("drift",), "forecast_scores": ("scores",)}
MAX_CALLS = 100
MAX_BYTES = 5_000_000
CALL_FIELDS = ("event_time", "agent", "model", "status", "latency_ms", "error_type",
               "prompt", "response")
DRIFT_FIELDS = ("event_time", "drift_type", "metric", "status", "score", "threshold",
                "samples", "action")


def _clean(value):
    """JSON has no timestamps and no NaN."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.isoformat()
    if hasattr(value, "item"):
        value = value.item()
    return None if isinstance(value, float) and value != value else value


def _pick(row: dict, fields: tuple) -> dict:
    return {f: row.get(f) for f in fields}


def _ledger(rows: list[dict]) -> dict:
    if not rows:
        return {"forecast": None, "runs": []}
    frame = pd.DataFrame(rows)
    issued = frame["event_time"].max()
    newest = frame[frame["event_time"] == issued]
    groups = frame.groupby("event_time")
    runs = pd.DataFrame({"values": groups.size(), "saved": groups["available_at"].max()})
    return {
        "forecast": {"issued": issued, "version": int(newest["model_version"].max()),
                     "rows": newest[["target_time", "metric", "predicted", "status"]]
                     .to_dict("records")},
        "runs": [{"issued": t, "saved": r["saved"], "values": int(r["values"])}
                 for t, r in runs.sort_index(ascending=False).iterrows()]}


def _states(rows: list[dict]) -> dict:
    """The newest state in full; older ones only for their alert changes."""
    out = []
    for row in sorted(rows, key=lambda r: r["event_time"], reverse=True):
        body = json.loads(row["state_json"])
        entry = {"event_time": row["event_time"], "changes": body["run"]["changes"]}
        if not out:
            report = body.get("report")
            entry["alerts"] = list(body["alerts"].values())
            entry["report"] = report and _pick(report, ("generator", "created_at", "text"))
        out.append(entry)
    return {"states": out}


def _calls(rows: list[dict]) -> dict:
    newest = sorted(rows, key=lambda r: r["event_time"], reverse=True)
    return {"calls": [_pick(r, CALL_FIELDS) for r in newest[:MAX_CALLS]]}


def _drift(rows: list[dict]) -> dict:
    """The newest result of every check."""
    newest = {(r["drift_type"], r["metric"]): _pick(r, DRIFT_FIELDS)
              for r in sorted(rows, key=lambda r: r["event_time"])}
    return {"drift": [newest[k] for k in sorted(newest)]}


def _scores(rows: list[dict]) -> dict:
    return {"scores": scoring.scoreboard(rows)}


BUILD = {"forecast_ledger": _ledger, "agent_state": _states, "agent_call_log": _calls,
         "drift_log": _drift, "forecast_scores": _scores}


def build(store, previous: dict | None = None, now=None) -> dict:
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    parts, failed = {}, []
    for table, days in DAYS.items():
        try:
            group = engineered.existing(store, BY_NAME[table])
            rows = [] if group is None else remote.read(group, now - pd.Timedelta(days=days))
            made = BUILD[table](rows)
            parts.update({n: {"as_of": now, "value": v} for n, v in made.items()})
        except Exception as exc:
            print(f"::warning::dashboard: {table} not read: {type(exc).__name__}")
            failed.append(table)
            if previous:
                parts.update({n: previous["parts"][n] for n in PARTS[table]
                              if n in previous["parts"]})
    if len(failed) == len(DAYS):
        raise RuntimeError("no table could be read")
    return _clean({"format": FORMAT, "read_at": now, "source": "Hopsworks",
                   "failed": failed, "parts": parts})


def dump(snapshot: dict, settings: Settings) -> str:
    text = redact(json.dumps(snapshot, allow_nan=False, separators=(",", ":")),
                  settings.secrets())
    if len(text.encode()) > MAX_BYTES:
        raise ValueError("the snapshot is too large to publish")
    json.loads(text)
    return text
