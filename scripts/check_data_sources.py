"""Small-sample feasibility checks for the approved data sources.

Usage (from the repository root):
    python scripts/check_data_sources.py
    python scripts/check_data_sources.py --include-onecall   # see warning below
    python scripts/check_data_sources.py --supplementary     # Open-Meteo, stations

If Python rejects a valid certificate on Windows, set CA_BUNDLE_FILE to a CA
bundle (e.g. the one shipped with Git). Verification stays on.

One Call 4.0 needs its own subscription with payment details on file, so its
requests are sent only when --include-onecall is given. The script never
follows pagination and never writes data to disk.

Exit codes: 0 no failures, 1 at least one request failed, 2 configuration
problem (bad value, or a required credential is missing).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import ConfigError, Settings, load_settings, redact  # noqa: E402
from src.data.http import (  # noqa: E402,F401  (re-exported for tests)
    TIMEOUT_SECONDS,
    ApiTimeout,
    AuthError,
    HttpError,
    MissingFieldError,
    NetworkError,
    RateLimitError,
    ResponseFormatError,
    SourceError,
    Transport,
    fetch_json,
    tls_context,
    urllib_transport,
)
from src.data.openmeteo import OPEN_METEO  # noqa: E402

OWM = "https://api.openweathermap.org"
AQICN = "https://api.waqi.info"
OPENAQ = "https://api.openaq.org/v3"

OFFSETS_DAYS = (30, 365, 730)
STALE_AFTER_HOURS = 3
FAR_STATION_KM = 50

# Supplementary investigation (no key needed for Open-Meteo).
SAMPLE_DATES = ("2024-12-15", "2025-12-15")
RECENT_DAYS_AGO = 10  # ERA5 is published about 5 days late
KARACHI_STATIONS = {
    "urban_unit": "A545356",
    "urban_resource_center": "A544699",
    "university_of_karachi": "A401143",
}
@dataclass
class Result:
    name: str
    status: str  # OK, NO_DATA, FAIL, SKIPPED
    detail: str
    data: dict = field(default_factory=dict)


def require(payload: Any, *path: Any) -> Any:
    """Return a nested value, raising MissingFieldError if absent or null."""
    current = payload
    for key in path:
        try:
            current = current[key]
        except (KeyError, IndexError, TypeError):
            current = None
        if current is None:
            raise MissingFieldError("missing field: " + ".".join(map(str, path)))
    return current


def _lookup(record: dict, dotted: str) -> Any:
    current: Any = record
    for key in dotted.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def presence(records: list[dict], paths: dict[str, str]) -> str:
    """Say which metrics appear in the sample. Absent values are not filled in."""
    found, absent = [], []
    for label, path in paths.items():
        hit = any(_lookup(r, path) is not None for r in records)
        (found if hit else absent).append(label)
    text = "present: " + (", ".join(found) or "none")
    if absent:
        text += "; not in sample: " + ", ".join(absent)
    return text


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%MZ")


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(math.sqrt(a))


class Checker:
    def __init__(
        self,
        settings: Settings,
        transport: Transport = urllib_transport,
        now: datetime | None = None,
    ):
        self.settings = settings
        self.transport = transport
        self.now = now or datetime.now(timezone.utc)

    def _get(self, url: str, params: dict, headers: dict | None = None) -> Any:
        return fetch_json(
            url,
            params,
            headers=headers,
            secrets=self.settings.secrets(),
            transport=self.transport,
        )

    def _owm_params(self, **extra: Any) -> dict:
        return {
            "lat": self.settings.city_lat,
            "lon": self.settings.city_lon,
            "appid": self.settings.openweather_api_key,
            **extra,
        }

    def _start_of(self, days_ago: int) -> int:
        moment = self.now - timedelta(days=days_ago)
        return int(moment.replace(minute=0, second=0, microsecond=0).timestamp())

    # OpenWeather ---------------------------------------------------------

    def current_weather(self) -> Result:
        payload = self._get(f"{OWM}/data/2.5/weather", self._owm_params(units="metric"))
        temp = require(payload, "main", "temp")
        humidity = require(payload, "main", "humidity")
        wind = require(payload, "wind", "speed")
        observed = require(payload, "dt")
        metrics = presence(
            [payload],
            {
                "temperature_C": "main.temp",
                "humidity": "main.humidity",
                "wind_speed_ms": "wind.speed",
                "wind_direction": "wind.deg",
                "precipitation_1h": "rain.1h",
                "uv_index": "uvi",
            },
        )
        return Result(
            "openweather_current",
            "OK",
            f"{_day(observed)} temp={temp}C humidity={humidity}% wind={wind}m/s; {metrics}",
        )

    def pollution_history(self, days_ago: int) -> Result:
        name = f"openweather_pollution_history_{days_ago}d"
        start = self._start_of(days_ago)
        payload = self._get(
            f"{OWM}/data/2.5/air_pollution/history",
            self._owm_params(start=start, end=start + 86400),
        )
        records = require(payload, "list")
        if not isinstance(records, list):
            raise ResponseFormatError("'list' is not an array")
        if not records:
            return Result(name, "NO_DATA", f"no records from {_day(start)}")
        first, last = require(records, 0, "dt"), require(records, -1, "dt")
        require(records, 0, "components")
        metrics = presence(
            records,
            {
                "aqi_1to5": "main.aqi",
                "pm2_5": "components.pm2_5",
                "pm10": "components.pm10",
                "no2": "components.no2",
                "so2": "components.so2",
                "co": "components.co",
                "o3": "components.o3",
            },
        )
        return Result(
            name,
            "OK",
            f"{len(records)} hourly records {_day(first)} to {_day(last)} (modelled); {metrics}",
        )

    def onecall_history(self, days_ago: int) -> Result:
        name = f"openweather_onecall_history_{days_ago}d"
        start = self._start_of(days_ago)
        payload = self._get(
            f"{OWM}/data/4.0/onecall/timeline/1h",
            self._owm_params(start=start, units="metric"),
        )
        records = require(payload, "data")
        if not isinstance(records, list):
            raise ResponseFormatError("'data' is not an array")
        if not records:
            return Result(name, "NO_DATA", f"no records from {_day(start)}")
        first = require(records, 0, "dt")
        require(records, 0, "temp")
        if abs(first - start) > 86400:
            return Result(
                name, "FAIL", f"asked for {_day(start)} but got {_day(first)}"
            )
        metrics = presence(
            records,
            {
                "temperature_C": "temp",
                "humidity": "humidity",
                "precipitation_1h": "rain.1h",
                "uv_index": "uvi",
                "wind_speed_ms": "wind_speed",
                "wind_direction": "wind_deg",
            },
        )
        return Result(
            name, "OK", f"{len(records)} records from {_day(first)}; {metrics}"
        )

    # AQICN ---------------------------------------------------------------

    def aqicn_live(self) -> Result:
        lat, lon = self.settings.city_lat, self.settings.city_lon
        return self._aqicn_feed("aqicn_live", f"geo:{lat};{lon}")

    def _aqicn_feed(self, name: str, feed: str) -> Result:
        lat, lon = self.settings.city_lat, self.settings.city_lon
        payload = self._get(
            f"{AQICN}/feed/{feed}/", {"token": self.settings.aqicn_token}
        )
        # AQICN reports errors with HTTP 200 and status="error".
        if require(payload, "status") != "ok":
            message = str(payload.get("data") or payload.get("message") or "unknown")
            message = redact(message[:200], self.settings.secrets())
            if "key" in message.lower():
                raise AuthError(message)
            if "quota" in message.lower():
                raise RateLimitError(message)
            raise HttpError(message)

        data = require(payload, "data")
        aqi = require(data, "aqi")
        station = require(data, "city", "name")
        geo = require(data, "city", "geo")
        iso = require(data, "time", "iso")
        try:
            observed = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
            age_hours = (self.now - observed).total_seconds() / 3600
            distance = haversine_km(lat, lon, float(geo[0]), float(geo[1]))
        except (ValueError, TypeError, IndexError):
            raise ResponseFormatError("unreadable station time or coordinates") from None

        metrics = presence(
            [data],
            {p: f"iaqi.{p}.v" for p in ("pm25", "pm10", "no2", "so2", "co", "o3")},
        )
        problems = []
        if str(aqi) == "-":
            problems.append("no current AQI value")
        if age_hours > STALE_AFTER_HOURS:
            problems.append(f"STALE: reading is {age_hours:.0f}h old")
        if distance > FAR_STATION_KM:
            problems.append(f"station is {distance:.0f} km away")
        detail = (
            f"station '{station}' ({distance:.1f} km), {iso}, "
            f"US-EPA AQI={aqi}; sub-indices {metrics}"
        )
        if problems:
            return Result(name, "NO_DATA", "; ".join(problems) + "; " + detail)
        return Result(name, "OK", detail)

    # OpenAQ (supplementary) ---------------------------------------------

    def openaq(self) -> list[Result]:
        headers = {"X-API-Key": self.settings.openaq_api_key}
        payload = self._get(
            f"{OPENAQ}/locations",
            {
                "coordinates": f"{self.settings.city_lat},{self.settings.city_lon}",
                "radius": 25000,
                "limit": 100,
            },
            headers,
        )
        sensors = []
        for location in require(payload, "results"):
            for sensor in location.get("sensors") or []:
                if _lookup(sensor, "parameter.name") != "pm25":
                    continue
                sensors.append(
                    (
                        _lookup(location, "datetimeFirst.utc") or "",
                        _lookup(location, "datetimeLast.utc") or "",
                        sensor.get("id"),
                        location.get("name"),
                    )
                )
        if not sensors:
            return [Result("openaq_locations", "NO_DATA", "no PM2.5 sensor within 25 km")]

        listing = "; ".join(
            f"{name} [{first[:10] or '?'} to {last[:10] or '?'}]"
            for first, last, _, name in sensors[:8]
        )
        results = [
            Result("openaq_locations", "OK", f"{len(sensors)} PM2.5 sensor(s): {listing}")
        ]
        for days_ago in OFFSETS_DAYS:
            start = datetime.fromtimestamp(self._start_of(days_ago), timezone.utc)
            day = start.strftime("%Y-%m-%d")
            name = f"openaq_pm25_{days_ago}d"
            covering = [s for s in sensors if s[0][:10] <= day <= s[1][:10]]
            if not covering:
                results.append(Result(name, "NO_DATA", f"no sensor spans {day}"))
                continue
            _, _, sensor_id, station = covering[0]
            hours = require(
                self._get(
                    f"{OPENAQ}/sensors/{sensor_id}/hours",
                    {
                        "datetime_from": start.isoformat(),
                        "datetime_to": (start + timedelta(days=1)).isoformat(),
                        "limit": 24,
                    },
                    headers,
                ),
                "results",
            )
            results.append(
                Result(
                    name,
                    "OK" if hours else "NO_DATA",
                    f"{len(hours)}/24 hourly values on {day} from {station}",
                )
            )
        return results

    # Open-Meteo (supplementary) -----------------------------------------

    def open_meteo(self, source: str, day: str) -> Result:
        url, units, extra = OPEN_METEO[source]
        name = f"{source}_{day}"
        lat, lon = self.settings.city_lat, self.settings.city_lon
        payload = self._get(
            url,
            {
                "latitude": lat,
                "longitude": lon,
                "start_date": day,
                "end_date": day,
                "hourly": ",".join(units),
                **extra,
            },
        )
        times = require(payload, "hourly", "time")
        distance = haversine_km(
            lat, lon, require(payload, "latitude"), require(payload, "longitude")
        )
        if distance > FAR_STATION_KM:
            return Result(name, "FAIL", f"grid cell is {distance:.0f} km away")
        parts, filled = [], 0
        for variable, unit in units.items():
            values = require(payload, "hourly", variable)
            returned = require(payload, "hourly_units", variable)
            if returned != unit:
                raise ResponseFormatError(
                    f"{variable} unit is '{returned}', expected '{unit}'"
                )
            count = sum(v is not None for v in values)
            filled += count
            sample = next((v for t, v in zip(times, values) if t == f"{day}T07:00"), None)
            parts.append(f"{variable}={sample}{unit} ({count}/{len(times)})")
        status = "OK" if filled else "NO_DATA"
        detail = f"grid {distance:.0f} km; 07:00 UTC: " + ", ".join(parts)
        return Result(name, status, detail)

    def supplementary(self) -> list[Result]:
        recent = (self.now - timedelta(days=RECENT_DAYS_AGO)).strftime("%Y-%m-%d")
        results: list[Result] = []
        for source in OPEN_METEO:
            for day in (*SAMPLE_DATES, recent):
                results += self._guard(
                    f"{source}_{day}", lambda: self.open_meteo(source, day)
                )
        if not self.settings.aqicn_token:
            results.append(
                Result("aqicn_stations", "SKIPPED", "AQICN_TOKEN is not set")
            )
            return results
        for label, station in KARACHI_STATIONS.items():
            results += self._guard(
                f"aqicn_{label}",
                lambda: self._aqicn_feed(f"aqicn_{label}", f"{station}"),
            )
        return results

    # Orchestration -------------------------------------------------------

    def _guard(self, name: str, call: Callable[[], Any]) -> list[Result]:
        try:
            outcome = call()
        except SourceError as exc:
            return [Result(name, "FAIL", f"{exc.kind}: {exc}")]
        except Exception as exc:  # never let a traceback print a URL
            return [Result(name, "FAIL", f"unexpected {type(exc).__name__}")]
        return outcome if isinstance(outcome, list) else [outcome]

    def run(self, include_onecall: bool = False) -> list[Result]:
        results: list[Result] = []

        if self.settings.openweather_api_key:
            results += self._guard("openweather_current", self.current_weather)
            for days in OFFSETS_DAYS:
                results += self._guard(
                    f"openweather_pollution_history_{days}d",
                    lambda: self.pollution_history(days),
                )
            if include_onecall:
                for days in OFFSETS_DAYS:
                    results += self._guard(
                        f"openweather_onecall_history_{days}d",
                        lambda: self.onecall_history(days),
                    )
            else:
                results.append(
                    Result(
                        "openweather_onecall_history",
                        "SKIPPED",
                        "needs One Call subscription; re-run with --include-onecall",
                    )
                )
        else:
            results.append(
                Result("openweather", "SKIPPED", "OPENWEATHER_API_KEY is not set")
            )

        if self.settings.aqicn_token:
            results += self._guard("aqicn_live", self.aqicn_live)
        else:
            results.append(Result("aqicn_live", "SKIPPED", "AQICN_TOKEN is not set"))
        results.append(
            Result(
                "aqicn_history",
                "SKIPPED",
                "not offered by the JSON API; no request made",
            )
        )

        if self.settings.openaq_api_key:
            results += self._guard("openaq", self.openaq)
        else:
            results.append(
                Result("openaq", "SKIPPED", "optional OPENAQ_API_KEY is not set")
            )
        return results


SETUP_HELP = """
To configure credentials locally (never paste them into chat or commit them):
  1. Copy .env.example to .env in the repository root.
  2. Fill in the values in a text editor. .env is ignored by Git.
  OpenWeather key: https://home.openweathermap.org/api_keys
  AQICN token:     https://aqicn.org/data-platform/token/
  OpenAQ key (optional): https://explore.openaq.org/register
""".rstrip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--include-onecall",
        action="store_true",
        help="send 3 One Call 4.0 requests (subscription with payment details needed)",
    )
    parser.add_argument(
        "--supplementary",
        action="store_true",
        help="run only the Open-Meteo and named Karachi station checks",
    )
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2

    checker = Checker(settings)
    if args.supplementary:
        results = checker.supplementary()
    else:
        results = checker.run(include_onecall=args.include_onecall)
    for result in results:
        line = f"{result.status:8} {result.name}: {result.detail}"
        print(redact(line, settings.secrets()))
    if args.supplementary:
        return 1 if any(r.status == "FAIL" for r in results) else 0

    missing = [
        name
        for name, value in (
            ("OPENWEATHER_API_KEY", settings.openweather_api_key),
            ("AQICN_TOKEN", settings.aqicn_token),
        )
        if not value
    ]
    if missing:
        print("\nMissing required credentials: " + ", ".join(missing))
        print(SETUP_HELP)
    if any(r.status == "FAIL" for r in results):
        return 1
    return 2 if missing else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # non-Latin station names on Windows
    sys.exit(main())
