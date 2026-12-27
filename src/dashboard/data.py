"""What the dashboard shows, read from Hopsworks. It writes nothing.

Every table is read on its own: one that fails or does not exist yet leaves a
gap that the page names, and never an invented value.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.agents import remote
from src.config import Settings, redact
from src.feature_store import engineered
from src.feature_store.schemas import BY_NAME

ROOT = Path(__file__).resolve().parent.parent.parent
PKT = "Asia/Karachi"
DAYS = {"forecast_ledger": 2, "agent_state": 8, "agent_call_log": 8, "drift_log": 22,
        "forecast_scores": 22}
STALE_AFTER = pd.Timedelta(hours=3)  # one missed hourly run is not yet news
METRICS = {  # name, unit, decimals
    "temperature_c": ("Temperature", "°C", 1),
    "relative_humidity_pct": ("Humidity", "%", 0),
    "wind_speed_ms": ("Wind speed", "m/s", 1),
    "wind_direction_deg": ("Wind direction", "°", 0),
    "us_aqi": ("US AQI", "", 0),
    "uv_index": ("UV index", "", 1),
    "rain_probability": ("Rain probability", "%", 0),
    "rainfall_mm": ("Rainfall", "mm", 2),
}
# docs/RETROSPECTIVE_EVALUATION.md: 2026, all 24 hours ahead together.
PAST = [  # metric, model, measure, score, simple method, its score, passed
    ("Temperature (°C)", "Random Forest", "MAE", 0.817, "GFS", 1.293, True),
    ("Humidity (%)", "LSTM", "MAE", 5.46, "Climatology", 9.61, True),
    ("Wind speed (m/s)", "LSTM", "MAE", 0.711, "Climatology", 1.242, True),
    ("Wind direction (°)", "LSTM", "MAE", 12.1, "GFS", 15.6, True),
    ("US AQI", "LSTM", "MAE", 10.19, "Persistence", 12.87, True),
    ("UV index", "Random Forest", "MAE", 0.199, "Climatology", 0.210, True),
    ("Rain probability", "Random Forest", "Brier", 0.0341, "Always zero", 0.0355, True),
    ("Rainfall (mm)", "LSTM", "RMSE", 0.0510, "Always zero", 0.0509, False),
]


def load(settings: Settings, store=None, now=None) -> dict:
    """{"tables": {name: rows or None if not created}, "errors": {name: why}}."""
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    if store is None:
        from src.agents.runtime import Hopsworks

        store = Hopsworks(settings).store
    tables, errors = {}, {}
    for name, days in DAYS.items():
        try:
            group = engineered.existing(store, BY_NAME[name])
            tables[name] = None if group is None else remote.read(
                group, now - pd.Timedelta(days=days))
        except Exception as exc:
            errors[name] = redact(f"{type(exc).__name__}: {exc}", settings.secrets())[:200]
    return {"tables": tables, "errors": errors, "read_at": now}


def local(moment) -> pd.Timestamp:
    """Karachi wall-clock time without a zone, so a browser shows it unchanged."""
    return pd.Timestamp(moment).tz_convert(PKT).tz_localize(None)


def clock(moment, day: bool = True) -> str:
    return local(moment).strftime("%a %H:%M" if day else "%H:%M")


def compass(degrees: float) -> str:
    names = ("north", "north-east", "east", "south-east", "south", "south-west", "west",
             "north-west")
    return names[round(degrees / 45) % 8]


def latest_forecast(ledger: list[dict] | None) -> pd.DataFrame:
    """One row per hour of the newest forecast; percentages as 0-100."""
    if not ledger:
        return pd.DataFrame()
    frame = pd.DataFrame(ledger)
    frame = frame[frame["event_time"] == frame["event_time"].max()]
    out = frame.pivot_table(index="target_time", columns="metric", values="predicted")
    out = out.reindex(columns=list(METRICS))
    out["rain_probability"] *= 100
    calm = frame[(frame["metric"] == "wind_direction_deg")
                 & (frame["status"] == "uncertain_low_wind")]["target_time"]
    out["calm"] = out.index.isin(calm)
    out.attrs.update(issued=str(frame["event_time"].max()),
                     version=int(frame["model_version"].max()))
    return out


def runs(ledger: list[dict] | None) -> pd.DataFrame:
    if not ledger:
        return pd.DataFrame()
    grouped = pd.DataFrame(ledger).groupby("event_time")
    out = pd.DataFrame({"values": grouped.size(), "saved": grouped["available_at"].max()})
    return out.sort_index(ascending=False)


def states(rows: list[dict] | None) -> list[dict]:
    """Saved agent states, newest first."""
    out = [{**row, **json.loads(row["state_json"])} for row in rows or []]
    return sorted(out, key=lambda r: r["event_time"], reverse=True)


def active_alerts(state: dict | None, now) -> list[dict]:
    if not state:
        return []
    order = ("severe", "warning", "advisory")
    found = [a for a in state["alerts"].values()
             if a["state"] == "active" and pd.Timestamp(a["expires_at"]) > pd.Timestamp(now)]
    return sorted(found, key=lambda a: (order.index(a["severity"]), a["key"]))


def hazard(name: str) -> str:
    return "UV" if name == "uv" else name.replace("_", " ")


def alert_text(alert: dict) -> str:
    text = alert.get("text") or f"{alert['explanation']} {alert['advice']}"
    return text[:1].upper() + text[1:].replace(" uv ", " UV ")


def alert_changes(found: list[dict]) -> pd.DataFrame:
    rows = [{"time": local(s["event_time"]), "change": c["change"],
             "alert": hazard(c["key"].split(":")[0]),
             "audience": c["key"].split(":")[-1], "severity": c["severity"]}
            for s in found for c in s["run"]["changes"]]
    return pd.DataFrame(rows)


def latest_drift(rows: list[dict] | None) -> pd.DataFrame:
    """The newest result of every check."""
    if not rows:
        return pd.DataFrame()
    frame = pd.DataFrame(rows).sort_values("event_time")
    return frame.drop_duplicates(["drift_type", "metric"], keep="last")


def read_json(name: str) -> dict:
    return json.loads((ROOT / "docs" / name).read_text(encoding="utf-8"))
