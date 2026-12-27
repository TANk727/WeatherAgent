"""Proposed feature group schemas. Declarations only: nothing is created remotely.

Every group has `event_time` (UTC) plus the common metadata columns. Hopsworks
adds event_time to the offline primary key and overwrites by primary key
online, so event_time must never change once a row is written.

`available_at` is when the value could first have been read. Point-in-time
selection must filter on it (available_at <= issue time); a fixed time buffer
is not enough.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime

# name -> type
COMMON = {
    "event_time": "timestamp",
    "available_at": "timestamp",
    "available_at_estimated": "boolean",
    "source": "string",
    "data_type": "string",  # reanalysis, modelled, measured, forecast, derived
    "ingested_at": "timestamp",
}

WEATHER = {
    "temperature_c": "double",
    "relative_humidity_pct": "double",
    "precipitation_mm": "double",
    "wind_speed_ms": "double",
    "wind_direction_deg": "double",
}
POLLUTANTS = {
    f"{name}_ugm3": "double"
    for name in ("pm2_5", "pm10", "no2", "so2", "co", "o3")
}


@dataclass(frozen=True)
class FeatureGroup:
    name: str
    version: int
    primary_key: tuple[str, ...]
    columns: dict[str, str]
    covers: str
    online: bool = False  # offline only unless the app needs low latency

    @property
    def schema(self) -> dict[str, str]:
        return {**self.columns, **COMMON}


GROUPS = (
    FeatureGroup(
        "weather_reference_hourly", 1, ("city", "event_time"),
        {"city": "string", **WEATHER},
        "Historical weather (ERA5 reanalysis)",
    ),
    FeatureGroup(
        "air_quality_reference_hourly", 1, ("city", "event_time"),
        {"city": "string", "us_aqi": "double", "uv_index": "double", **POLLUTANTS},
        "Historical and recent CAMS modelled air quality",
    ),
    FeatureGroup(
        "live_modelled_conditions", 1, ("city", "provider", "event_time"),
        {"city": "string", "provider": "string", **WEATHER,
         "openweather_aqi_1to5": "int", "us_aqi": "double",
         "uv_index": "double", **POLLUTANTS},
        "Live modelled weather and air quality (OpenWeather, Open-Meteo)",
    ),
    FeatureGroup(
        "station_measurements", 1, ("station_id", "event_time"),
        {"station_id": "string", "us_aqi": "double", "pm2_5_us_aqi": "double",
         "pm10_us_aqi": "double", "pm2_5_ugm3": "double"},
        "Measured station readings (needs provider permission to store AQICN)",
    ),
    FeatureGroup(
        "forecast_inputs_hourly", 1, ("city", "model", "lead_day", "event_time"),
        {"city": "string", "model": "string", "lead_day": "int", **WEATHER},
        "Archived and live forecast inputs; event_time is the valid time",
    ),
    # Engineered features (two wide groups) are declared in engineered.py.
    # Append-only. Reference values arrive later and are kept apart, so a
    # stored forecast is never rewritten. See src/agents/ledger_hopsworks.py.
    FeatureGroup(
        "forecast_ledger", 1, ("forecast_id",),
        {"forecast_id": "string", "city": "string", "model_name": "string",
         "model_version": "int", "bundle_version": "string", "model_family": "string",
         "metric": "string", "horizon_h": "int", "target_time": "timestamp",
         "predicted": "double", "unit": "string", "status": "string"},
        "Every forecast, with its model version and availability",
    ),
    # The agents' memory and logs, all append-only. See src/agents/remote.py.
    FeatureGroup(
        "agent_state", 1, ("state_id",),
        {"state_id": "string", "city": "string", "forecast_status": "string",
         "active_alerts": "int", "changes": "int", "errors": "int",
         "report_id": "string", "state_json": "string"},
        "One snapshot per agent run: alerts, last report, drift breaches, errors",
    ),
    FeatureGroup(
        "agent_call_log", 1, ("call_id",),
        {"call_id": "string", "agent": "string", "model": "string", "prompt": "string",
         "response": "string", "status": "string", "latency_ms": "int",
         "error_type": "string", "error_message": "string"},
        "Every LLM call; status failed or rejected forms the failure log",
    ),
    FeatureGroup(
        "drift_log", 1, ("drift_id",),
        {"drift_id": "string", "city": "string", "window_end": "string",
         "metric": "string", "drift_type": "string", "status": "string",
         "score": "double", "threshold": "double", "samples": "int",
         "action": "string", "model_version": "int"},
        "Drift check results per day and every change of status, with the action",
    ),
    FeatureGroup(
        "forecast_scores", 1, ("forecast_id",),
        {"forecast_id": "string", "city": "string", "model_name": "string",
         "model_version": "int", "model_family": "string", "metric": "string",
         "horizon_h": "int", "issue_time": "timestamp", "target_time": "timestamp",
         "predicted": "double", "actual": "double", "error": "double",
         "baseline": "double", "baseline_error": "double", "experimental": "boolean"},
        "Scored forecasts; actual values are modelled references (ERA5, CAMS)",
    ),
)
BY_NAME = {group.name: group for group in GROUPS}


def forecast_id(model_name: str, model_version: int, issued: datetime,
                target: datetime, metric: str) -> str:
    """Deterministic, so re-running a forecast job updates instead of adding."""
    if issued.utcoffset() is None or target.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    text = "|".join(
        (model_name, str(model_version), str(int(issued.timestamp())),
         str(int(target.timestamp())), metric)
    )
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def deduplicate(rows: list[dict], group: FeatureGroup) -> list[dict]:
    """Keep the latest row per primary key and event time before an insert."""
    keys = dict.fromkeys((*group.primary_key, "event_time"))
    latest: dict[tuple, dict] = {}
    for row in rows:
        if any(row.get(k) is None for k in keys):
            raise ValueError(f"{group.name}: a key column is missing")
        latest[tuple(row[k] for k in keys)] = row
    return list(latest.values())
