"""Build features locally. Nothing is uploaded or trained.

    python scripts/build_features.py                 # history (offline)
    python scripts/build_features.py --live          # features for the current hour
    python scripts/build_features.py --check-parity 2026-12-17T00  # live vs history

Outputs go to data/processed/features/ (ignored by Git).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.config import load_settings  # noqa: E402
from src.forecasting import dataset, features, live_inputs  # noqa: E402

DATA = ROOT / "data" / "processed"
OUT = DATA / "features"


def history_inputs():
    forecast = dataset.read_csv(DATA / f"forecast_{live_inputs.MODEL}_hourly.csv")
    era5 = dataset.read_csv(DATA / "era5_weather_hourly.csv")
    cams = dataset.read_csv(DATA / "cams_air_quality_hourly.csv")
    return dataset.weather_inputs(forecast), dataset.air_inputs(cams), era5, cams


def build(weather, air, issue_times):
    return (features.issue_features(weather, air, issue_times),
            features.horizon_features(weather, issue_times))


def build_history() -> dict:
    weather, air, era5, cams = history_inputs()
    # Stop 24 h before the archive ends: beyond that a forecast is absent only
    # because the file stops, which would not happen at inference.
    last = weather.index.max() - features.HOUR * max(features.HORIZONS)
    issue_times = pd.date_range(weather.index.min(), last, freq="h")
    issue, horizon = build(weather, air, issue_times)
    targets = dataset.add_targets(horizon, era5, cams)
    labelled = targets.filter(like="target_").drop(columns="target_time", errors="ignore")
    keep = labelled.notna().any(axis=1)  # rows with no label at all are excluded
    horizon, targets = horizon[keep].reset_index(drop=True), targets[keep].reset_index(drop=True)
    targets["split"] = dataset.split_names(targets["issue_time"], targets["target_time"])
    issue = issue.loc[issue.index.isin(horizon["issue_time"])]

    OUT.mkdir(parents=True, exist_ok=True)
    issue.to_parquet(OUT / "issue_features.parquet")
    horizon.to_parquet(OUT / "horizon_features.parquet", index=False)
    targets.to_parquet(OUT / "targets.parquet", index=False)
    names = features.feature_names(issue, horizon)
    report = {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "forecast_model": live_inputs.MODEL,
        "issue_features_shape": list(issue.shape),
        "horizon_features_shape": list(horizon.shape),
        "targets_shape": list(targets.shape),
        "feature_count": len(names),
        "features": names,
        "issue_time_range": [str(issue.index.min()), str(issue.index.max())],
        "split_rows": {k: int(v) for k, v in targets["split"].value_counts().items()},
        "eligible": dataset.eligibility(targets),
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def current_hour() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(timezone.utc)).floor("h")


def build_live() -> None:
    settings = load_settings()
    weather, air = live_inputs.load_live(settings.city_lat, settings.city_lon)
    issue_times = pd.DatetimeIndex([current_hour()])
    table = features.model_table(*build(weather, air, issue_times))
    OUT.mkdir(parents=True, exist_ok=True)
    table.to_parquet(OUT / "live_features.parquet", index=False)
    missing = table.drop(columns=["issue_time", "target_time"]).isna().sum(axis=1)
    print(f"issue time {issue_times[0]}: {table.shape[0]} rows, {table.shape[1]} columns, "
          f"at most {int(missing.max())} empty values in a row")


def check_parity(moment: str) -> int:
    """Features for a past T from the live APIs against the stored history."""
    settings = load_settings()
    issue_times = pd.DatetimeIndex([pd.Timestamp(moment, tz="UTC")])
    age = (current_hour() - issue_times[0]) // timedelta(days=1)
    past = live_inputs.load_live(settings.city_lat, settings.city_lon,
                                 past_days=live_inputs.PAST_DAYS + int(age) + 1)
    weather, air, _, _ = history_inputs()
    live = features.model_table(*build(*past, issue_times))
    stored = features.model_table(*build(weather, air, issue_times))
    columns = stored.columns.drop(["issue_time", "target_time"])
    a, b = live[columns].to_numpy("float64"), stored[columns].to_numpy("float64")
    same = np.isclose(a, b, atol=1e-4, rtol=1e-5, equal_nan=True)
    print(f"parity at {issue_times[0]}: {int(same.sum())} of {same.size} values equal")
    for name, ok in zip(columns, same.all(axis=0)):
        if not ok:
            i = list(columns).index(name)
            print(f"  differs: {name} (largest {np.nanmax(np.abs(a[:, i] - b[:, i])):.4g})")
    return 0 if same.all() else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--check-parity", metavar="UTC_HOUR")
    args = parser.parse_args(argv)
    if args.live:
        build_live()
        return 0
    if args.check_parity:
        return check_parity(args.check_parity)
    report = build_history()
    print(json.dumps({k: v for k, v in report.items() if k not in ("features", "eligible")},
                     indent=2))
    for name, counts in report["eligible"].items():
        print(f"{name}: {counts['final_fit_before_2026']} training rows; folds "
              + ", ".join(f"{f} {c['train']}/{c['validation']}" for f, c in counts["folds"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
