"""Download archived forecasts and compare them with the ERA5 backfill.

    python scripts/backfill_history.py         # first, creates the ERA5 file
    python scripts/measure_forecast_gap.py     # resumable

Free Open-Meteo endpoints only (non-commercial use). Exit codes: 0 done,
1 a download failed (run again to resume), 2 configuration or input problem.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import ConfigError, load_settings  # noqa: E402
from src.data.backfill import START_DATE, Backfill, BackfillError  # noqa: E402
from src.data.forecast_gap import FORECAST_SOURCES, gap_report, load_series  # noqa: E402


def main(data_dir: Path = ROOT / "data") -> int:
    reference_path = data_dir / "processed" / "era5_weather_hourly.csv"
    if not reference_path.is_file():
        print("ERA5 file missing: run scripts/backfill_history.py first")
        return 2
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2

    reference = load_series(reference_path)
    end = date.fromisoformat(max(reference)[:10])
    job = Backfill(settings, data_dir, log=print)
    forecasts, audits, status = {}, {}, 0
    for source in FORECAST_SOURCES:
        try:
            summary = job.run_source(source, START_DATE, end)
        except BackfillError as exc:
            print(f"FAIL {exc}")
            status = 1
            continue
        model = source.name.removeprefix("forecast_")
        audits[model] = summary
        forecasts[model] = load_series(Path(summary["csv_path"]))

    report = {
        "reference": "ERA5 reanalysis (not ground truth)",
        "period_utc": [min(reference), max(reference)],
        "http_requests": job.requests,
        "weighted_calls": round(job.weighted_calls, 1),
        "cache_hits": job.cache_hits,
        "downloads": audits,
        "gap": gap_report(forecasts, reference),
    }
    path = data_dir / "processed" / "forecast_gap.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"requests={job.requests} weighted={job.weighted_calls:.1f} -> {path}")
    return status


if __name__ == "__main__":
    sys.exit(main())
