"""What the dashboard pages show, taken from a snapshot (`snapshot.py`).

The source is the public file by default, so no key is needed. For a local run,
`DASHBOARD_SOURCE` can be `hopsworks` or the path of a snapshot file.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Callable

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
PUBLIC = "https://raw.githubusercontent.com/TANk727/WeatherAgent/dashboard-data/snapshot.json"
MAX_BYTES = 5_000_000
PKT = "Asia/Karachi"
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


def load(source: str | None = None, opener: Callable = urllib.request.urlopen) -> dict:
    source = source or os.environ.get("DASHBOARD_SOURCE") or PUBLIC
    if source == "hopsworks":
        from src.agents.runtime import Hopsworks
        from src.config import load_settings
        from src.dashboard import snapshot

        return snapshot.build(Hopsworks(load_settings()).store)
    if source.startswith("https://"):
        with opener(source, timeout=20) as response:
            text = response.read(MAX_BYTES + 1)
        if len(text) > MAX_BYTES:
            raise ValueError("the snapshot is too large")
    else:
        text = Path(source).read_bytes()
    found = json.loads(text)
    if found.get("format") != 1:
        raise ValueError("unknown snapshot format")
    return found


def local(moment) -> pd.Timestamp:
    """Karachi wall-clock time without a zone, so a browser shows it unchanged."""
    return pd.Timestamp(moment).tz_convert(PKT).tz_localize(None)


def clock(moment, day: bool = True) -> str:
    return local(moment).strftime("%a %H:%M" if day else "%H:%M")


def compass(degrees: float) -> str:
    names = ("north", "north-east", "east", "south-east", "south", "south-west", "west",
             "north-west")
    return names[round(degrees / 45) % 8]


def hours(forecast: dict | None) -> pd.DataFrame:
    """One row per hour of the newest forecast; percentages as 0-100."""
    if not forecast or not forecast["rows"]:
        return pd.DataFrame()
    frame = pd.DataFrame(forecast["rows"])
    frame["target_time"] = pd.to_datetime(frame["target_time"], utc=True)
    out = frame.pivot_table(index="target_time", columns="metric", values="predicted")
    out = out.reindex(columns=list(METRICS))
    out["rain_probability"] *= 100
    calm = frame[(frame["metric"] == "wind_direction_deg")
                 & (frame["status"] == "uncertain_low_wind")]["target_time"]
    out["calm"] = out.index.isin(calm)
    return out


def active_alerts(state: dict | None, now) -> list[dict]:
    if not state:
        return []
    order = ("severe", "warning", "advisory")
    found = [a for a in state["alerts"]
             if a["state"] == "active" and pd.Timestamp(a["expires_at"]) > pd.Timestamp(now)]
    return sorted(found, key=lambda a: (order.index(a["severity"]), a["key"]))


def hazard(name: str) -> str:
    return "UV" if name == "uv" else name.replace("_", " ")


def alert_text(alert: dict) -> str:
    text = alert.get("text") or f"{alert['explanation']} {alert['advice']}"
    return text[:1].upper() + text[1:].replace(" uv ", " UV ")


def alert_changes(states: list[dict]) -> pd.DataFrame:
    rows = [{"time": local(s["event_time"]), "change": c["change"],
             "alert": hazard(c["key"].split(":")[0]),
             "audience": c["key"].split(":")[-1], "severity": c["severity"]}
            for s in states for c in s["changes"]]
    return pd.DataFrame(rows)


def read_json(name: str) -> dict:
    return json.loads((ROOT / "docs" / name).read_text(encoding="utf-8"))
