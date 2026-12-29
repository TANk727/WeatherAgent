"""Write docs/climate.json, the aggregates the dashboard's climate page draws.

    python scripts/climate_json.py

Offline: reads data/processed (run the backfill scripts and run_eda.py's
inputs first; both are git-ignored, so the result is committed). Every value is
an aggregate. All statistics use the development period (before TEST_START);
only the monthly rainfall totals include later months, as a coverage check.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import timezone
from pathlib import Path
from statistics import fmean

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]

from run_eda import SEASONS, WET_MM, group_mean, joined_rows  # noqa: E402
from src.data.forecast_gap import load_series  # noqa: E402
from src.eda import stats  # noqa: E402

PROFILES = ("temperature_2m", "relative_humidity_2m", "precipitation", "wind_speed_10m",
            "us_aqi", "uv_index")
CORRELATED = (("temperature_2m", "Temperature"), ("relative_humidity_2m", "Humidity"),
              ("precipitation", "Rain"), ("wind_speed_10m", "Wind"), ("uv_index", "UV"),
              ("us_aqi", "US AQI"), ("pm2_5", "PM2.5"), ("pm10", "PM10"),
              ("nitrogen_dioxide", "NO2"), ("ozone", "Ozone"))
BINS, LAGS = 20, 72
ATTRIBUTION = ("Weather: ERA5 reanalysis. Air quality and UV: CAMS model, containing "
               "Copernicus Atmosphere Monitoring Service information. Both through "
               "Open-Meteo.com (CC BY 4.0). Neither is a station measurement.")


def build(rows: list[dict], weather: dict) -> dict:
    """`rows`: development-period hours in time order. `weather`: every
    downloaded ERA5 hour, {time_utc: values}."""
    def column(name):
        return [r[name] for r in rows]

    def profile(key, name):
        return [round(v, 3) for v in group_mean(rows, key, name).values()]

    dist = {}
    for name in PROFILES:
        values = column(name)
        if name == "precipitation":
            values = [v for v in values if v >= WET_MM]
        elif name == "uv_index":
            values = [v for v in values if v > 0]
        low, high = min(values), max(values)
        width = (high - low) / BINS or 1
        counts = [0] * BINS
        for v in values:
            counts[min(BINS - 1, int((v - low) / width))] += 1
        dist[name] = {"low": round(low, 2), "high": round(high, 2), "hours": counts}

    particles, bins = column("pm2_5"), defaultdict(list)
    for i in range(23, len(rows)):
        bins[int(fmean(particles[i - 23:i + 1]) // 5) * 5].append(rows[i]["us_aqi"])

    totals, counted = defaultdict(float), defaultdict(int)
    for stamp, row in weather.items():
        totals[stamp[:7]] += row["precipitation"]
        counted[stamp[:7]] += 1
    months = sorted(totals)

    return {
        "format": 1,
        "attribution": ATTRIBUTION,
        # UTC months, as the development period is defined in UTC.
        "period": {"from": f"{rows[0]['local'].astimezone(timezone.utc):%Y-%m}",
                   "to": f"{rows[-1]['local'].astimezone(timezone.utc):%Y-%m}",
                   "hours": len(rows)},
        "month": {n: profile(lambda r: r["local"].month, n) for n in PROFILES},
        "hour": {n: profile(lambda r: r["local"].hour, n) for n in PROFILES},
        "dist": dist,
        "acf": {n: [round(stats.autocorrelation(column(n), lag), 3)
                    for lag in range(1, LAGS + 1)] for n in PROFILES},
        "rose": {season.split(" (")[0]: [round(share, 4) for share in stats.sector_frequencies(
            [r["wind_direction_10m"] for r in rows
             if r["local"].month in inside and r["wind_speed_10m"] >= 1.5])]
            for season, inside in SEASONS.items()},
        "corr": {"labels": [label for _, label in CORRELATED],
                 "matrix": [[round(stats.pearson(column(a), column(b)), 2)
                             for b, _ in CORRELATED] for a, _ in CORRELATED]},
        "pm": [[edge, round(fmean(found), 1)] for edge, found in sorted(bins.items())
               if len(found) >= 24],
        # A month's UTC hours, so "complete" means every hour of that month.
        "rain": [{"month": m, "mm": round(totals[m], 1), "hours": counted[m],
                  "retrospective": m >= "2026"} for m in months],
    }


def main(processed: Path = ROOT / "data" / "processed",
         out: Path = ROOT / "docs" / "climate.json") -> int:
    needed = ("era5_weather_hourly.csv", "cams_air_quality_hourly.csv")
    missing = [n for n in needed if not (processed / n).is_file()]
    if missing:
        print("Missing datasets (run the backfill scripts first): " + ", ".join(missing))
        return 2
    made = build(joined_rows(processed), load_series(processed / needed[0]))
    out.write_text(json.dumps(made, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{out.name}: {made['period']}, {out.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
