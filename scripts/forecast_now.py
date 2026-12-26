"""Forecast the current hour with the latest local champion bundle.

    python scripts/forecast_now.py

Fetches Open-Meteo only (free, approved). Writes the full result to
data/processed/production/forecast_latest.json (ignored by Git).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.config import load_settings  # noqa: E402
from src.data.http import SourceError  # noqa: E402
from src.forecasting import inference, live_inputs  # noqa: E402

BUNDLES = ROOT / "models" / "production"
OUT = ROOT / "data" / "processed" / "production" / "forecast_latest.json"


def main() -> int:
    version = (BUNDLES / "LATEST").read_text(encoding="utf-8").strip()
    bundle = inference.Bundle.load(BUNDLES / version)
    settings = load_settings()
    try:
        weather, air = live_inputs.load_live(settings.city_lat, settings.city_lon)
    except (SourceError, ValueError) as exc:
        print(f"unavailable: live inputs could not be read ({type(exc).__name__})")
        return 1
    result = bundle.forecast(weather, air, pd.Timestamp.now(tz="UTC").floor("h"))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"{result['issue_time']} status={result['status']} bundle={version}")
    for warning in result["warnings"]:
        print("  warning:", warning)
    for row in result["forecasts"]:
        if row["horizon_h"] in (1, 6, 12, 24):
            print(f"+{row['horizon_h']:>2} h " + "  ".join(
                f"{name}={entry['value']}" + ("" if entry["status"] in ("ok", "experimental")
                                              else f" [{entry['status']}]")
                for name, entry in row["values"].items()))
    return 0 if result["status"] != "unavailable" else 1


if __name__ == "__main__":
    sys.exit(main())
