"""Forecast the current hour with the approved champion bundle.

    python scripts/forecast_now.py             # follow the champion in the registry
    python scripts/forecast_now.py --offline   # last verified or pinned local bundle

Weather inputs come from Open-Meteo only (free, approved). Writes the full result to
data/processed/production/forecast_latest.json (ignored by Git).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.config import load_settings  # noqa: E402
from src.data.http import SourceError  # noqa: E402
from src.feature_store import connection  # noqa: E402
from src.forecasting import champion, live_inputs  # noqa: E402

BUNDLES = ROOT / "models" / "production"
CACHE = ROOT / "models" / "champion_cache"
PINS = ROOT / "docs" / "model_registry.json"
OUT = ROOT / "data" / "processed" / "production" / "forecast_latest.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    settings = load_settings()

    def registry_of_project():
        return connection.connect(settings).get_model_registry()

    try:
        bundle, origin = champion.resolve(
            None if args.offline else registry_of_project,
            json.loads(PINS.read_text(encoding="utf-8")), CACHE, BUNDLES)
    except champion.NoChampion as exc:
        print(f"unavailable: {exc}")
        return 1
    try:
        weather, air = live_inputs.load_live(settings.city_lat, settings.city_lon)
    except (SourceError, ValueError) as exc:
        print(f"unavailable: live inputs could not be read ({type(exc).__name__})")
        return 1
    result = bundle.forecast(weather, air, pd.Timestamp.now(tz="UTC").floor("h"))
    result["champion"] = origin
    if origin.get("failures"):
        result["warnings"].append(
            f"champion from {origin['source']}, not checked against the registry")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"{result['issue_time']} status={result['status']} bundle={bundle.manifest['version']} from {origin['source']}")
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
