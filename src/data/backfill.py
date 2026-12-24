"""Resumable monthly backfill of hourly history from Open-Meteo.

Two datasets are kept separate: ERA5 reanalysis weather and CAMS modelled air
quality. Each month is cached as a raw JSON file, so an interrupted run resumes
where it stopped. Missing values stay empty; nothing is filled or interpolated.
All timestamps are UTC, with a Karachi-local column for display.
"""

from __future__ import annotations

import csv
import json
import os
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from src.config import Settings
from src.data.http import (
    ApiTimeout,
    HttpError,
    NetworkError,
    RateLimitError,
    ResponseFormatError,
    SourceError,
    Transport,
    fetch_json,
    urllib_transport,
)
from src.data.openmeteo import FORECAST_ARCHIVES, OPEN_METEO

SPECS = {**OPEN_METEO, **FORECAST_ARCHIVES}

START_DATE = date(2024, 1, 1)
# Pakistan has had no daylight saving since 2009; a fixed offset avoids needing
# the tzdata package on Windows.
KARACHI = timezone(timedelta(hours=5), "Asia/Karachi")
# Months ending within this window are re-requested if they still have gaps.
UNSETTLED_DAYS = 30
RETRY_DELAYS = (2, 8, 30)
RATE_LIMIT_DELAYS = (65, 130, 300)
PAUSE_SECONDS = 1.0


@dataclass(frozen=True)
class Source:
    name: str
    api: str  # key in SPECS
    data_type: str
    product: str
    attribution: str
    live_equivalent: str
    # Drop trailing days with gaps (publication delay). Off for forecast
    # archives, where a gap is a finding to report, not a delay.
    trim_incomplete: bool = True

    @property
    def url(self) -> str:
        return SPECS[self.api][0]

    @property
    def units(self) -> dict[str, str]:
        return SPECS[self.api][1]

    @property
    def extra(self) -> dict[str, str]:
        return SPECS[self.api][2]


SOURCES = (
    Source(
        name="era5_weather",
        api="era5_reanalysis",
        data_type="reanalysis",
        product="ERA5 via Open-Meteo Historical Weather API",
        attribution=(
            "Weather data by Open-Meteo.com (CC BY 4.0). Generated using "
            "Copernicus Climate Change Service information."
        ),
        live_equivalent=(
            "None: ERA5 lags about 5 days. Live use needs Open-Meteo forecast "
            "data, which differs from ERA5."
        ),
    ),
    Source(
        name="cams_air_quality",
        api="cams_air_quality",
        data_type="modelled",
        product="CAMS global via Open-Meteo Air Quality API",
        attribution=(
            "Weather data by Open-Meteo.com (CC BY 4.0). Contains modified "
            "Copernicus Atmosphere Monitoring Service information."
        ),
        live_equivalent="Open-Meteo Air Quality API (same CAMS global domain).",
    ),
)

# Physically possible ranges. Values outside are counted, never altered.
VALID_RANGES = {
    "temperature_2m": (-20, 60),
    "relative_humidity_2m": (0, 100),
    "precipitation": (0, 500),
    "wind_speed_10m": (0, 100),
    "wind_direction_10m": (0, 360),
    "us_aqi": (0, 1000),
    "uv_index": (0, 20),
}


class BackfillError(Exception):
    """A month could not be downloaded. Cached months are kept."""


def month_chunks(start: date, end: date) -> list[tuple[str, date, date]]:
    """Split an inclusive date range into calendar-month pieces."""
    chunks = []
    first = start
    while first <= end:
        next_month = (first.replace(day=1) + timedelta(days=32)).replace(day=1)
        last = min(end, next_month - timedelta(days=1))
        chunks.append((f"{first:%Y-%m}", first, last))
        first = next_month
    return chunks


def call_weight(variables: int, days: int) -> float:
    """Open-Meteo counts long or wide requests as several calls."""
    return max(1.0, variables / 10) * max(1.0, days / 14)


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="")
    os.replace(temporary, path)


def validate(payload: Any, source: Source, first: date, last: date) -> None:
    """Reject responses whose shape, time zone, units or dates are unexpected."""
    try:
        if payload["utc_offset_seconds"] != 0:
            raise ResponseFormatError("response is not in UTC")
        hourly, units = payload["hourly"], payload["hourly_units"]
        times = hourly["time"]
        for variable, unit in source.units.items():
            if units[variable] != unit:
                raise ResponseFormatError(
                    f"{variable} unit is '{units[variable]}', expected '{unit}'"
                )
            if len(hourly[variable]) != len(times):
                raise ResponseFormatError(f"{variable} length differs from time")
        for stamp in times:
            moment = datetime.strptime(stamp, "%Y-%m-%dT%H:%M")
            if moment.minute or not first <= moment.date() <= last:
                raise ResponseFormatError(f"unexpected timestamp {stamp}")
    except (KeyError, TypeError, ValueError) as exc:
        raise ResponseFormatError(f"malformed response ({type(exc).__name__})") from None


class Backfill:
    def __init__(
        self,
        settings: Settings,
        data_dir: Path,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
        now: datetime | None = None,
        refresh: bool = False,
        log: Callable[[str], None] = lambda message: None,
    ):
        self.settings = settings
        self.raw_dir = data_dir / "raw" / "open_meteo"
        self.processed_dir = data_dir / "processed"
        self.transport = transport
        self.sleep = sleep
        self.now = now or datetime.now(timezone.utc)
        self.refresh = refresh
        self.log = log
        self.requests = 0
        self.weighted_calls = 0.0
        self.cache_hits = 0

    def latest_possible_day(self) -> date:
        """Yesterday (UTC): today is incomplete and later hours are forecasts."""
        return self.now.date() - timedelta(days=1)

    def _params(self, source: Source, first: date, last: date) -> dict:
        return {
            "latitude": self.settings.city_lat,
            "longitude": self.settings.city_lon,
            "start_date": first.isoformat(),
            "end_date": last.isoformat(),
            "hourly": ",".join(source.units),
            "timezone": "UTC",
            **source.extra,
        }

    def _cached(self, path: Path, source: Source, params: dict, first: date, last: date):
        if self.refresh or not path.is_file():
            return None
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if stored["request"] != params:
                return None
            payload = stored["response"]
            validate(payload, source, first, last)
        except (ValueError, KeyError, TypeError, ResponseFormatError):
            return None
        if (self.now.date() - last).days <= UNSETTLED_DAYS:
            if any(None in payload["hourly"][v] for v in source.units):
                return None
        return payload

    def _request(self, source: Source, params: dict, days: int) -> Any:
        network_tries = limit_tries = 0
        while True:
            self.requests += 1
            self.weighted_calls += call_weight(len(source.units), days)
            try:
                return fetch_json(source.url, params, transport=self.transport)
            except RateLimitError as exc:
                text = str(exc).lower()
                # Waiting minutes cannot clear a longer quota.
                if "daily" in text or "hourly" in text or "monthly" in text:
                    raise
                if limit_tries >= len(RATE_LIMIT_DELAYS):
                    raise
                delay = RATE_LIMIT_DELAYS[limit_tries]
                limit_tries += 1
            except (ApiTimeout, NetworkError, HttpError) as exc:
                permanent = (
                    isinstance(exc, HttpError) and (exc.status or 0) < 500
                ) or "CERTIFICATE_VERIFY_FAILED" in str(exc)
                if permanent or network_tries >= len(RETRY_DELAYS):
                    raise
                delay = RETRY_DELAYS[network_tries]
                network_tries += 1
            self.log(f"retrying in {delay}s")
            self.sleep(delay)

    def fetch_month(
        self, source: Source, label: str, first: date, last: date
    ) -> dict:
        path = self.raw_dir / source.name / f"{label}.json"
        params = self._params(source, first, last)
        cached = self._cached(path, source, params, first, last)
        if cached is not None:
            self.cache_hits += 1
            return cached
        try:
            payload = self._request(source, params, (last - first).days + 1)
            validate(payload, source, first, last)
        except SourceError as exc:
            raise BackfillError(f"{source.name} {label}: {exc.kind}: {exc}") from None
        record = {
            "source": source.name,
            "product": source.product,
            "data_type": source.data_type,
            "url": source.url,
            "request": params,
            "fetched_at": self.now.isoformat(),
            "response": payload,
        }
        _write_atomic(path, json.dumps(record))
        self.log(f"downloaded {source.name} {label}")
        self.sleep(PAUSE_SECONDS)
        return payload

    def run_source(self, source: Source, start: date, end: date) -> dict:
        """Download, merge and write one dataset. Returns its audit summary."""
        end = min(end, self.latest_possible_day())
        if start > end:
            raise BackfillError("start date is after the latest complete day")
        rows: dict[str, dict] = {}
        duplicates = conflicts = 0
        grid = None
        for label, first, last in month_chunks(start, end):
            payload = self.fetch_month(source, label, first, last)
            grid = {k: payload.get(k) for k in ("latitude", "longitude", "elevation")}
            hourly = payload["hourly"]
            for index, stamp in enumerate(hourly["time"]):
                row = {v: hourly[v][index] for v in source.units}
                if stamp in rows:
                    duplicates += 1
                    conflicts += rows[stamp] != row
                rows[stamp] = row

        last_complete = (
            self._last_complete_day(rows, source, start, end)
            if source.trim_incomplete
            else end
        )
        if last_complete is None:
            raise BackfillError(f"{source.name}: no complete day in range")
        limit = f"{last_complete.isoformat()}T23:00"
        kept = {stamp: rows[stamp] for stamp in sorted(rows) if stamp <= limit}

        summary = self._audit(source, kept, start, last_complete)
        summary.update(
            duplicates_removed=duplicates,
            conflicting_duplicates=conflicts,
            requested_end=end.isoformat(),
            days_not_yet_complete=(end - last_complete).days,
            grid=grid,
        )
        summary.update(self._write(source, kept, summary))
        return summary

    @staticmethod
    def _last_complete_day(
        rows: dict, source: Source, start: date, end: date
    ) -> date | None:
        """Latest day with all 24 hours and no gap; later days are unpublished."""
        day = end
        while day >= start:
            stamps = (f"{day.isoformat()}T{hour:02d}:00" for hour in range(24))
            if all(
                s in rows and all(rows[s][v] is not None for v in source.units)
                for s in stamps
            ):
                return day
            day -= timedelta(days=1)
        return None

    def _audit(self, source: Source, rows: dict, start: date, end: date) -> dict:
        expected = ((end - start).days + 1) * 24
        missing, out_of_range = {}, {}
        for variable in source.units:
            values = [r[variable] for r in rows.values() if r[variable] is not None]
            missing[variable] = round(100 * (expected - len(values)) / expected, 4)
            base = variable.split("_previous_day")[0]
            low, high = VALID_RANGES.get(base, (0, float("inf")))
            out_of_range[variable] = sum(not low <= v <= high for v in values)
        summary = {
            "source": source.name,
            "data_type": source.data_type,
            "rows": len(rows),
            "expected_rows": expected,
            "absent_timestamps": expected - len(rows),
            "earliest_utc": f"{min(rows)}Z",
            "latest_utc": f"{max(rows)}Z",
            "missing_percent": missing,
            "out_of_range": out_of_range,
        }
        if "precipitation" in source.units:
            wet_by_month: dict[str, int] = {}
            for stamp, row in rows.items():
                wet = (row["precipitation"] or 0) > 0
                wet_by_month[stamp[:7]] = wet_by_month.get(stamp[:7], 0) + wet
            summary["nonzero_rain_hours"] = sum(wet_by_month.values())
            summary["nonzero_rain_hours_by_month"] = wet_by_month
            summary["total_precipitation_mm"] = round(
                sum(r["precipitation"] or 0 for r in rows.values()), 1
            )
        return summary

    def _write(self, source: Source, rows: dict, summary: dict) -> dict:
        self.processed_dir.mkdir(parents=True, exist_ok=True)
        path = self.processed_dir / f"{source.name}_hourly.csv"
        temporary = path.with_suffix(".csv.tmp")
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                ["time_utc", "time_karachi", *source.units, "source", "data_type"]
            )
            for stamp, row in rows.items():
                moment = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
                writer.writerow(
                    [
                        f"{stamp}:00Z",
                        moment.astimezone(KARACHI).isoformat(),
                        *("" if row[v] is None else row[v] for v in source.units),
                        source.name,
                        source.data_type,
                    ]
                )
        os.replace(temporary, path)

        metadata = {
            "product": source.product,
            "url": source.url,
            "data_type": source.data_type,
            "units": source.units,
            "request_options": source.extra,
            "city": {"lat": self.settings.city_lat, "lon": self.settings.city_lon},
            "licence": "CC BY 4.0; Open-Meteo free API is for non-commercial use",
            "attribution": source.attribution,
            "live_equivalent": source.live_equivalent,
            "time_zones": {"time_utc": "UTC", "time_karachi": "UTC+05:00"},
            "written_at": self.now.isoformat(),
            "audit": summary,
        }
        meta_path = self.processed_dir / f"{source.name}_hourly.meta.json"
        _write_atomic(meta_path, json.dumps(metadata, indent=2))
        return {
            "csv_path": str(path),
            "csv_bytes": path.stat().st_size,
            "metadata_path": str(meta_path),
        }
