"""Validate the processed datasets and produce EDA statistics and figures.

    python scripts/run_eda.py

Offline: reads data/processed only. Integrity checks cover every row. All
exploratory statistics and figures use the development period (before
TEST_START); only the rainfall coverage figure shows later months.
Writes data/processed/validation_report.json, eda_summary.json and
docs/figures/*.svg. Exit codes: 0 valid, 1 a check failed, 2 data missing.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import fmean

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.data.backfill import KARACHI  # noqa: E402
from src.data.forecast_gap import load_series  # noqa: E402
from src.data.splits import TEST_START, VALIDATION_FOLDS, is_development  # noqa: E402
from src.data.validation import common_coverage, parse_utc, validate_dataset  # noqa: E402
from src.eda import stats, svg  # noqa: E402

DATASETS = (
    "era5_weather",
    "cams_air_quality",
    "forecast_best_match",
    "forecast_gfs_seamless",
    "forecast_ecmwf_ifs025",
)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
SEASONS = {  # Karachi convention used in this project
    "winter (Dec-Feb)": (12, 1, 2),
    "pre-monsoon (Mar-May)": (3, 4, 5),
    "monsoon (Jun-Sep)": (6, 7, 8, 9),
    "post-monsoon (Oct-Nov)": (10, 11),
}
METRICS = (
    "temperature_2m", "relative_humidity_2m", "precipitation", "wind_speed_10m",
    "us_aqi", "pm2_5", "pm10", "nitrogen_dioxide", "sulphur_dioxide",
    "carbon_monoxide", "ozone", "uv_index",
)
LAGS = (1, 3, 6, 12, 24, 48, 72)
WET_MM = 0.1
INTENSITY = (("0.1-1", 0.1, 1), ("1-2.5", 1, 2.5), ("2.5-7.6", 2.5, 7.6), (">=7.6", 7.6, 1e9))


def integrity_problems(report: dict) -> list[str]:
    problems = []
    for name, data in report.items():
        for key in ("duplicate_timestamps", "missing_hours", "out_of_order",
                    "off_hour_timestamps", "karachi_time_mismatches"):
            if data[key]:
                problems.append(f"{name}: {key}={data[key]}")
        for key in ("units_cover_columns", "source_matches_file"):
            if not data[key]:
                problems.append(f"{name}: {key} failed")
    return problems


def joined_rows(processed: Path) -> list[dict]:
    """Development-period hours present in both reference datasets."""
    weather = load_series(processed / "era5_weather_hourly.csv")
    air = load_series(processed / "cams_air_quality_hourly.csv")
    rows = []
    for stamp in sorted(weather.keys() & air.keys()):
        moment = parse_utc(stamp)
        if not is_development(moment):
            continue
        row = {**weather[stamp], **air[stamp], "local": moment.astimezone(KARACHI)}
        row["wind_u"], row["wind_v"] = stats.wind_components(
            row["wind_speed_10m"], row["wind_direction_10m"]
        )
        rows.append(row)
    return rows


def group_mean(rows, key, variable):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row[variable])
    return {k: fmean(v) for k, v in sorted(groups.items())}


def rainfall(rows: list[dict]) -> dict:
    wet = [r["precipitation"] for r in rows if r["precipitation"] >= WET_MM]
    daily = defaultdict(float)
    for row in rows:
        daily[row["local"].date()] += row["precipitation"]
    return {
        "hours": len(rows),
        "wet_hours": len(wet),
        "wet_share_percent": 100 * len(wet) / len(rows),
        "wet_days_1mm": sum(v >= 1 for v in daily.values()),
        "days": len(daily),
        "intensity_hours": {
            label: sum(low <= v < high for v in wet) for label, low, high in INTENSITY
        },
        "wet_share_by_season_percent": {
            season: 100 * fmean(
                r["precipitation"] >= WET_MM for r in rows if r["local"].month in months
            )
            for season, months in SEASONS.items()
        },
    }


def build_summary(rows: list[dict]) -> dict:
    series = {v: [r[v] for r in rows] for v in (*METRICS, "wind_u", "wind_v")}
    names = list(series)
    moving = [r["wind_direction_10m"] for r in rows if r["wind_speed_10m"] >= 1.5]
    return {
        "period_utc_before": TEST_START.isoformat(),
        "hours": len(rows),
        "describe": {v: stats.describe(series[v]) for v in METRICS},
        "hourly_profile_karachi": {
            v: group_mean(rows, lambda r: r["local"].hour, v) for v in METRICS
        },
        "monthly_profile": {
            v: group_mean(rows, lambda r: r["local"].month, v) for v in METRICS
        },
        "seasonal_mean": {
            v: {
                season: fmean(r[v] for r in rows if r["local"].month in months)
                for season, months in SEASONS.items()
            }
            for v in METRICS
        },
        "monthly_trend": {
            v: group_mean(rows, lambda r: f"{r['local']:%Y-%m}", v) for v in METRICS
        },
        "correlation": {
            "variables": names,
            "matrix": [[stats.pearson(series[a], series[b]) for b in names] for a in names],
        },
        "autocorrelation": {
            v: {lag: stats.autocorrelation(series[v], lag) for lag in LAGS}
            for v in METRICS
        },
        # corr(AQI now, driver `lag` hours earlier)
        "lagged_correlation_with_us_aqi": {
            v: {
                lag: stats.pearson(series["us_aqi"][lag:], series[v][: len(rows) - lag])
                for lag in (0, 6, 12, 24, 48)
            }
            for v in METRICS + ("wind_u", "wind_v")
            if v != "us_aqi"
        },
        "wind_direction": {
            "hours_used": len(moving),
            "all": stats.circular_summary(moving),
            "by_season": {
                season: stats.circular_summary(
                    [r["wind_direction_10m"] for r in rows
                     if r["local"].month in months and r["wind_speed_10m"] >= 1.5]
                )
                for season, months in SEASONS.items()
            },
        },
        "rainfall": rainfall(rows),
    }


def figures(rows: list[dict], summary: dict, processed: Path, folder: Path) -> list[Path]:
    note = "Development period 2024-2025. Weather: ERA5 reanalysis. AQI, UV, pollutants: CAMS model."
    shown = (
        ("temperature_2m", "Temperature (°C)"),
        ("relative_humidity_2m", "Relative humidity (%)"),
        ("precipitation", "Precipitation (mean mm per hour)"),
        ("wind_speed_10m", "Wind speed (m/s)"),
        ("us_aqi", "US AQI"),
        ("uv_index", "UV index"),
    )
    charts = {}
    charts["monthly_climatology"] = svg.small_multiples(
        "Monthly averages", note,
        [dict(title=label, labels=MONTHS, values=list(summary["monthly_profile"][v].values()),
              kind="bar" if v == "precipitation" else "line", every=2) for v, label in shown],
    )
    charts["diurnal_cycle"] = svg.small_multiples(
        "Average day, by Karachi local hour", note,
        [dict(title=label, labels=[f"{h:02d}" for h in range(24)],
              values=list(summary["hourly_profile_karachi"][v].values()),
              kind="bar" if v == "precipitation" else "line", every=3) for v, label in shown],
    )
    panels = []
    for variable, label in shown:
        values = [r[variable] for r in rows]
        if variable == "precipitation":
            values = [v for v in values if v >= WET_MM]
            label = "Precipitation, wet hours only (mm)"
        elif variable == "uv_index":
            values = [v for v in values if v > 0]
            label = "UV index, hours above 0"
        low, high = min(values), max(values)
        width = (high - low) / 20
        counts = [0] * 20
        for v in values:
            counts[min(19, int((v - low) / width))] += 1
        panels.append(dict(title=label, labels=[f"{low + i * width:.0f}" for i in range(20)],
                           values=counts, kind="bar", every=4))
    charts["distributions"] = svg.small_multiples("Distributions (hours per bin)", note, panels)
    charts["autocorrelation"] = svg.small_multiples(
        "Autocorrelation at lags of 1 to 72 hours", note,
        [dict(title=label, labels=[str(i) for i in range(1, 73)],
              values=[stats.autocorrelation([r[v] for r in rows], i) for i in range(1, 73)],
              every=12) for v, label in shown],
    )
    wanted = ["temperature_2m", "relative_humidity_2m", "precipitation", "wind_speed_10m",
              "wind_u", "wind_v", "uv_index", "us_aqi", "pm2_5", "pm10",
              "nitrogen_dioxide", "sulphur_dioxide", "carbon_monoxide", "ozone"]
    labels = ["temperature", "humidity", "precipitation", "wind speed", "wind u", "wind v",
              "UV", "US AQI", "PM2.5", "PM10", "NO2", "SO2", "CO", "O3"]
    names, matrix = summary["correlation"]["variables"], summary["correlation"]["matrix"]
    index = [names.index(v) for v in wanted]
    charts["correlation"] = svg.heatmap(
        "Hourly Pearson correlation", "Development period 2024-2025.", labels,
        [[matrix[i][j] for j in index] for i in index],
    )
    charts["wind_rose"] = svg.wind_rose(
        "Where the wind comes from",
        "ERA5, 2024-2025, hours with wind of at least 1.5 m/s.",
        [
            (season, stats.sector_frequencies(
                [r["wind_direction_10m"] for r in rows
                 if r["local"].month in months and r["wind_speed_10m"] >= 1.5]))
            for season, months in SEASONS.items()
        ],
    )
    bins = defaultdict(list)
    pm = [r["pm2_5"] for r in rows]
    for i in range(23, len(rows)):
        bins[int(fmean(pm[i - 23 : i + 1]) // 5) * 5].append(rows[i]["us_aqi"])
    kept = sorted(k for k, v in bins.items() if len(v) >= 24)
    charts["aqi_vs_pm25"] = svg.small_multiples(
        "US AQI against 24-hour mean PM2.5", "CAMS model, 2024-2025. Mean AQI per 5 µg/m³ bin with at least 24 hours.",
        [dict(title="Mean US AQI by 24-hour PM2.5 bin", labels=[str(k) for k in kept],
              values=[fmean(bins[k]) for k in kept], every=2)], columns=1,
    )
    monthly = defaultdict(float)
    for stamp, row in load_series(processed / "era5_weather_hourly.csv").items():
        monthly[stamp[:7]] += row["precipitation"]
    keys = sorted(monthly)
    charts["rain_monthly_totals"] = svg.small_multiples(
        "ERA5 monthly rainfall, all downloaded months",
        "Coverage check only: 2026 is a retrospective period, already inspected. ERA5 understates local downpours.",
        [dict(title="Millimetres per month", labels=[k[2:] for k in keys],
              values=[monthly[k] for k in keys], kind="bar", every=4)], columns=1,
    )
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, content in charts.items():
        path = folder / f"{name}.svg"
        path.write_text(content, encoding="utf-8")
        paths.append(path)
    return paths


def main(data_dir: Path = ROOT / "data", figure_dir: Path = ROOT / "docs" / "figures") -> int:
    processed = data_dir / "processed"
    paths = [processed / f"{name}_hourly.csv" for name in DATASETS]
    missing = [p.name for p in paths if not p.is_file()]
    if missing:
        print("Missing datasets (run the backfill scripts first): " + ", ".join(missing))
        return 2

    report = {p.stem.removesuffix("_hourly"): validate_dataset(p) for p in paths}
    problems = integrity_problems(report)
    (processed / "validation_report.json").write_text(
        json.dumps(
            {"datasets": report, "common_coverage": common_coverage(paths),
             "problems": problems, "checked_at": datetime.now(KARACHI).isoformat()},
            indent=2,
        ),
        encoding="utf-8",
    )
    for name, data in report.items():
        totals = {k: sum(v[k] for v in data["variables"].values())
                  for k in ("missing", "out_of_range", "suspicious_zeros")}
        print(f"{name}: rows={data['rows']} dup={data['duplicate_timestamps']} "
              f"gaps={data['missing_hours']} {totals}")
    print("common coverage:", common_coverage(paths))
    print("problems:", problems or "none")

    rows = joined_rows(processed)
    summary = build_summary(rows)
    summary["validation_folds"] = [
        [name, start.isoformat(), end.isoformat()] for name, start, end in VALIDATION_FOLDS
    ]
    (processed / "eda_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    written = figures(rows, summary, processed, figure_dir)
    print(f"EDA hours={len(rows)} figures={len(written)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
