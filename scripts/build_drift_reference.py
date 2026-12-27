"""Write config/drift_reference.json from the local 2024-2025 history.

    python scripts/build_drift_reference.py

Inputs come from the GFS previous-day-1 and CAMS files; prediction references
from ERA5 and CAMS values. Only distributions are stored, no rows.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.agents import drift  # noqa: E402

DATA = ROOT / "data" / "processed"


def _read(name: str) -> pd.DataFrame:
    frame = pd.read_csv(DATA / name)
    return frame.set_index(pd.to_datetime(frame["time_utc"], utc=True))


def main() -> int:
    forecast = _read("forecast_gfs_seamless_hourly.csv")
    era5 = _read("era5_weather_hourly.csv")
    cams = _read("cams_air_quality_hourly.csv")
    series = {
        "temperature_2m_d1": forecast["temperature_2m_previous_day1"],
        "relative_humidity_2m_d1": forecast["relative_humidity_2m_previous_day1"],
        "wind_speed_10m_d1": forecast["wind_speed_10m_previous_day1"],
        "us_aqi": cams["us_aqi"], "uv_index": cams["uv_index"],
        "temperature_c": era5["temperature_2m"],
        "relative_humidity_pct": era5["relative_humidity_2m"],
        "wind_speed_ms": era5["wind_speed_10m"],
    }
    reference = drift.build_reference(series, drift.load(drift.CONFIG))
    drift.REFERENCE.write_text(json.dumps(reference, separators=(",", ":")), encoding="utf-8")
    for name, entry in reference["variables"].items():
        print(f"{name}: PSI threshold {entry['threshold']} "
              f"({entry['calibration_windows']} windows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
