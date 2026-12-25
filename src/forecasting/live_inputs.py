"""Live inputs, in the same shape as the historical loader returns.

Open-Meteo only (approved for inference): Previous Runs for the forecast day-1
and day-2 fields, Air Quality for CAMS. Availability is applied by
`features.py`, not trusted from the field name: the live API fills
`previous_dayN` with the latest run where the earlier one does not exist yet.
"""

from __future__ import annotations

import pandas as pd

from src.data.http import Transport, fetch_json, urllib_transport
from src.data.openmeteo import AIR_UNITS, FORECAST_ARCHIVES, LEAD_UNITS
from src.forecasting.dataset import air_inputs, weather_inputs
from src.forecasting.features import LEADS, WEATHER_VARS

MODEL = "gfs_seamless"  # the only model with a measured publication delay
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
PAST_DAYS = 16  # 168 h lags and windows, plus the 24 h CAMS delay


def _table(data: dict, units: dict) -> pd.DataFrame:
    for name, unit in units.items():
        if data["hourly_units"][name] != unit:
            raise ValueError(f"unexpected unit for {name}")
    hourly = data["hourly"]
    index = pd.to_datetime(hourly["time"], utc=True)
    return pd.DataFrame({name: hourly[name] for name in units},
                        index=index, dtype="float64")


def load_live(lat: float, lon: float, past_days: int = PAST_DAYS,
              transport: Transport = urllib_transport) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(weather, air). Two requests, no key, nothing stored."""
    common = {"latitude": lat, "longitude": lon, "timezone": "UTC",
              "past_days": past_days, "forecast_days": 3}
    url, _, options = FORECAST_ARCHIVES[f"forecast_{MODEL}"]
    lead_units = {f"{name}_previous_day{d}": LEAD_UNITS[f"{name}_previous_day{d}"]
                  for name in WEATHER_VARS for d in LEADS}
    forecast = fetch_json(url, {**common, **options, "hourly": ",".join(lead_units)},
                          transport=transport)
    air = fetch_json(AIR_URL, {**common, "domains": "cams_global",
                               "hourly": ",".join(AIR_UNITS)}, transport=transport)
    return (weather_inputs(_table(forecast, lead_units)),
            air_inputs(_table(air, AIR_UNITS)))
