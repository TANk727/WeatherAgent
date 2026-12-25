"""Current readings from the approved providers, as `live_modelled_conditions` rows.

Every row keeps its provider, the provider's own timestamp and the time it was
fetched. Values a provider did not return stay empty. AQICN is checked for
availability only: its readings are never turned into rows or printed.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from src.config import Settings
from src.data.backfill import VALID_RANGES
from src.data.http import (
    ApiTimeout, HttpError, NetworkError, RateLimitError, SourceError,
    Transport, fetch_json, urllib_transport,
)
from src.data.openmeteo import AIR_UNITS, FORECAST_MODELS, WEATHER_UNITS
from src.feature_store.schemas import BY_NAME

GROUP = BY_NAME["live_modelled_conditions"]
CITY = "karachi"
MAX_AGE = timedelta(hours=3)
MAX_FUTURE = timedelta(minutes=15)
MAX_DISTANCE_KM = 50
RETRY_DELAYS = (5, 20)
# Known Karachi stations, tried if the location lookup gives no fresh one.
AQICN_STATIONS = ("A545356", "A544699", "A401143")

OWM = "https://api.openweathermap.org/data/2.5"
AQICN = "https://api.waqi.info/feed"
OPEN_METEO_WEATHER = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"

WEATHER_COLUMNS = {
    "temperature_2m": "temperature_c",
    "relative_humidity_2m": "relative_humidity_pct",
    "precipitation": "precipitation_mm",
    "wind_speed_10m": "wind_speed_ms",
    "wind_direction_10m": "wind_direction_deg",
}
AIR_COLUMNS = {
    "us_aqi": "us_aqi", "uv_index": "uv_index", "pm2_5": "pm2_5_ugm3",
    "pm10": "pm10_ugm3", "nitrogen_dioxide": "no2_ugm3",
    "sulphur_dioxide": "so2_ugm3", "carbon_monoxide": "co_ugm3", "ozone": "o3_ugm3",
}


class Rejected(Exception):
    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status = status


@dataclass
class Reading:
    provider: str
    status: str  # ok, stale, outside_area, invalid, unavailable, not_configured
    detail: str
    row: dict | None = None


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(math.sqrt(a))


class Collector:
    def __init__(self, settings: Settings, now: datetime | None = None,
                 transport: Transport = urllib_transport,
                 sleep: Callable[[float], None] = time.sleep):
        self.settings = settings
        self.now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
        self.transport = transport
        self.sleep = sleep

    def get(self, url: str, params: dict) -> Any:
        for delay in (*RETRY_DELAYS, None):
            try:
                return fetch_json(url, params, transport=self.transport,
                                  secrets=self.settings.secrets(), timeout=30)
            except (ApiTimeout, NetworkError, RateLimitError, HttpError) as exc:
                status = getattr(exc, "status", None)
                permanent = isinstance(exc, HttpError) and (status or 0) < 500
                if delay is None or permanent:
                    raise
                self.sleep(delay)

    def check_area(self, lat: Any, lon: Any) -> None:
        away = distance_km(self.settings.city_lat, self.settings.city_lon,
                           float(lat), float(lon))
        if not away <= MAX_DISTANCE_KM:
            raise Rejected("outside_area", f"location is {away:.0f} km from the city")

    def check_fresh(self, moment: datetime) -> None:
        if self.now - moment > MAX_AGE:
            raise Rejected("stale", "reading is older than 3 hours")
        if moment - self.now > MAX_FUTURE:
            raise Rejected("invalid", "reading is dated in the future")

    def row(self, provider: str, moment: datetime, values: dict) -> dict:
        self.check_fresh(moment)
        row = {name: None for name in GROUP.schema}
        for name, value in values.items():
            if value is None:
                continue
            number = int(value) if GROUP.schema[name] == "int" else float(value)
            if not math.isfinite(number) or (number < 0 and name != "temperature_c"):
                raise Rejected("invalid", f"{name} is not a possible value")
            row[name] = number
        for source, column in {**WEATHER_COLUMNS, **AIR_COLUMNS}.items():
            limits = VALID_RANGES.get(source)
            if limits and row[column] is not None and not limits[0] <= row[column] <= limits[1]:
                raise Rejected("invalid", f"{column} is out of range")
        if row["openweather_aqi_1to5"] not in (None, 1, 2, 3, 4, 5):
            raise Rejected("invalid", "OpenWeather AQI is not 1-5")
        row.update(
            city=CITY, provider=provider, source=provider, data_type="modelled",
            event_time=moment, available_at=self.now,
            available_at_estimated=False, ingested_at=self.now,
        )
        return row

    def _owm_params(self, **extra: str) -> dict:
        return {"lat": self.settings.city_lat, "lon": self.settings.city_lon,
                "appid": self.settings.openweather_api_key, **extra}

    def openweather_weather(self, provider: str) -> dict:
        data = self.get(f"{OWM}/weather", self._owm_params(units="metric"))
        self.check_area(data["coord"]["lat"], data["coord"]["lon"])
        main, wind = data["main"], data["wind"]
        return self.row(provider, datetime.fromtimestamp(data["dt"], timezone.utc), {
            "temperature_c": main["temp"],
            "relative_humidity_pct": main["humidity"],
            # Omitted by the provider when it reports no rain: left empty, not 0.
            "precipitation_mm": (data.get("rain") or {}).get("1h"),
            "wind_speed_ms": wind["speed"],
            "wind_direction_deg": wind.get("deg"),
        })

    def openweather_pollution(self, provider: str) -> dict:
        data = self.get(f"{OWM}/air_pollution", self._owm_params())
        self.check_area(data["coord"]["lat"], data["coord"]["lon"])
        record = data["list"][0]
        parts = record["components"]
        return self.row(provider, datetime.fromtimestamp(record["dt"], timezone.utc), {
            "openweather_aqi_1to5": record["main"]["aqi"],
            **{f"{name}_ugm3": parts.get(name)
               for name in ("pm2_5", "pm10", "no2", "so2", "co", "o3")},
        })

    def _open_meteo(self, provider: str, url: str, units: dict, columns: dict,
                    extra: dict) -> dict:
        """Latest complete hour, with the same definitions as the history."""
        data = self.get(url, {
            "latitude": self.settings.city_lat, "longitude": self.settings.city_lon,
            "hourly": ",".join(units), "timezone": "UTC",
            "past_hours": 6, "forecast_hours": 1, **extra,
        })
        self.check_area(data["latitude"], data["longitude"])
        for name, unit in units.items():
            if data["hourly_units"][name] != unit:
                raise Rejected("invalid", f"unexpected unit for {name}")
        hourly = data["hourly"]
        for index in range(len(hourly["time"]) - 1, -1, -1):
            moment = datetime.fromisoformat(hourly["time"][index]).replace(tzinfo=timezone.utc)
            values = {columns[n]: hourly[n][index] for n in units}
            if moment <= self.now and all(v is not None for v in values.values()):
                return self.row(provider, moment, values)
        raise Rejected("unavailable", "no complete hour returned")

    def openmeteo_weather(self, provider: str, model: str) -> dict:
        return self._open_meteo(provider, OPEN_METEO_WEATHER, WEATHER_UNITS,
                                WEATHER_COLUMNS, {"models": model, "wind_speed_unit": "ms"})

    def openmeteo_air(self, provider: str) -> dict:
        return self._open_meteo(provider, OPEN_METEO_AIR, AIR_UNITS, AIR_COLUMNS,
                                {"domains": "cams_global"})

    def aqicn_status(self) -> Reading:
        """Operational status only. No reading is returned or described."""
        name = "aqicn_station"
        if not self.settings.aqicn_token:
            return Reading(name, "not_configured", "AQICN_TOKEN is not set")
        feeds = (f"geo:{self.settings.city_lat};{self.settings.city_lon}", *AQICN_STATIONS)
        seen = []
        for feed in feeds:
            status = self._aqicn_feed(feed)
            if status == "ok":
                return Reading(name, "ok", "fresh station in area; not stored (no permission)")
            seen.append(status)
        worst = next((s for s in ("stale", "outside_area", "invalid") if s in seen), "unavailable")
        return Reading(name, worst, f"no fresh station in area ({len(feeds)} checked)")

    def _aqicn_feed(self, feed: str) -> str:
        try:
            payload = self.get(f"{AQICN}/{feed}/", {"token": self.settings.aqicn_token})
            if payload["status"] != "ok":
                return "unavailable"
            data = payload["data"]
            self.check_area(*data["city"]["geo"][:2])
            self.check_fresh(datetime.fromisoformat(data["time"]["iso"].replace("Z", "+00:00")))
        except Rejected as exc:
            return exc.status
        except Exception:  # never echo provider content
            return "unavailable"
        return "ok"

    def _guard(self, provider: str, call: Callable[[str], dict]) -> Reading:
        try:
            return Reading(provider, "ok", "read", call(provider))
        except Rejected as exc:
            return Reading(provider, exc.status, str(exc))
        except SourceError as exc:
            return Reading(provider, "unavailable", f"{exc.kind}: {exc}")
        except Exception as exc:  # a malformed payload must not stop the others
            return Reading(provider, "invalid", f"unexpected response ({type(exc).__name__})")

    def collect(self, skip: frozenset[str] | set[str] = frozenset()) -> list[Reading]:
        """Read every provider not in `skip` (already stored for this hour).

        AQICN stores nothing, so it is checked only when `skip` is empty.
        """
        readings = []
        for provider, call in (("openweather_current", self.openweather_weather),
                               ("openweather_air_pollution", self.openweather_pollution)):
            if provider in skip:
                continue
            if self.settings.openweather_api_key:
                readings.append(self._guard(provider, call))
            else:
                readings.append(Reading(provider, "not_configured", "OPENWEATHER_API_KEY is not set"))
        for model in FORECAST_MODELS:
            if f"openmeteo_{model}" not in skip:
                readings.append(self._guard(
                    f"openmeteo_{model}", lambda p, m=model: self.openmeteo_weather(p, m)))
        if "openmeteo_cams_global" not in skip:
            readings.append(self._guard("openmeteo_cams_global", self.openmeteo_air))
        if not skip:
            readings.append(self.aqicn_status())
        return readings
