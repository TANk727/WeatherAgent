"""Phase 6A: refit the frozen champions on the latest readable history.

    python scripts/refit_champions.py --fetch     # snapshot Open-Meteo history first
    python scripts/refit_champions.py             # refit from the snapshot

Same configurations as the frozen models: forest parameters, feature subsets,
and each LSTM's selected epoch count. No search, no cross-validation, so these
models have no holdout score of their own. The snapshot and the bundle are
separate from the experimental files, which stay unchanged. Outputs:
data/processed/production/ and models/production/<version>/ (ignored by Git).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from scripts.run_baselines import peak_memory_mb  # noqa: E402
from src.data.splits import TRAIN_START  # noqa: E402
from src.forecasting import dataset, features, forest, inference, lstm, selection  # noqa: E402

DATA = ROOT / "data"
SNAPSHOT = DATA / "processed" / "production"
CSV = SNAPSHOT / "processed"
FEATURES = SNAPSHOT / "features"
BUNDLES = ROOT / "models" / "production"
FILES = ("era5_weather_hourly.csv", "cams_air_quality_hourly.csv",
         "forecast_gfs_seamless_hourly.csv")


def fetch() -> None:
    """Approved free Open-Meteo history, into the snapshot folder only."""
    from src.config import load_settings
    from src.data.backfill import SOURCES, START_DATE, Backfill
    from src.data.forecast_gap import FORECAST_SOURCES

    for source in (*(s.name for s in SOURCES), "forecast_gfs_seamless"):
        cache = DATA / "raw" / "open_meteo" / source
        if cache.is_dir():  # settled months are reused, not requested again
            shutil.copytree(cache, SNAPSHOT / "raw" / "open_meteo" / source, dirs_exist_ok=True)
    job = Backfill(load_settings(), SNAPSHOT, log=print)
    gfs = [s for s in FORECAST_SOURCES if s.name == "forecast_gfs_seamless"]
    for source in (*SOURCES, *gfs):
        summary = job.run_source(source, START_DATE, job.latest_possible_day())
        outside = {k: v for k, v in summary["out_of_range"].items() if v}
        print(f"{source.name}: to {summary['latest_utc']}, out of range {outside or 'none'}")
    print(f"requests={job.requests} cache_hits={job.cache_hits}")


def build_tables():
    """(issue, horizon, targets) from the snapshot; every (T, h) row is kept."""
    forecast = dataset.read_csv(CSV / "forecast_gfs_seamless_hourly.csv")
    cams = dataset.read_csv(CSV / "cams_air_quality_hourly.csv")
    era5 = dataset.read_csv(CSV / "era5_weather_hourly.csv")
    weather, air = dataset.weather_inputs(forecast), dataset.air_inputs(cams)
    last = weather.index.max() - features.HOUR * max(features.HORIZONS)
    times = pd.date_range(weather.index.min(), last, freq="h")
    issue = features.issue_features(weather, air, times)
    horizon = features.horizon_features(weather, times)
    targets = dataset.add_targets(horizon, era5, cams)
    FEATURES.mkdir(parents=True, exist_ok=True)
    issue.to_parquet(FEATURES / "issue_features.parquet")
    horizon.to_parquet(FEATURES / "horizon_features.parquet", index=False)
    targets.to_parquet(FEATURES / "targets.parquet", index=False)
    return issue, horizon, targets


def refit(version: str, cutoff: pd.Timestamp) -> Path:
    import sklearn
    import torch

    from scripts import train_lstm

    torch.set_num_threads(4)
    issue, horizon, targets = build_tables()
    arrays = lstm.Arrays(issue[list(lstm.SEQUENCE)], horizon, targets)
    subsets = json.loads((DATA / "processed" / "baselines" / "feature_subsets.json")
                         .read_text(encoding="utf-8"))["subsets"]
    folder = BUNDLES / version
    if folder.exists():
        raise SystemExit(f"bundle {version} already exists")
    folder.mkdir(parents=True)
    models = {}
    for name, family in inference.CHAMPIONS.items():
        started = time.perf_counter()
        mask = dataset.training_mask(targets, name, cutoff).to_numpy()
        newest = targets.loc[mask, "target_time"].max()
        if newest + dataset.LABEL_DELAY[name] > cutoff:
            raise RuntimeError(f"{name}: a label was not readable at the cutoff")
        entry = {"family": family, "training_rows": int(mask.sum()), "cutoff": str(cutoff),
                 "first_label": str(targets.loc[mask, "target_time"].min()),
                 "last_label": str(newest)}
        recent = np.flatnonzero(mask)[-24 * 200:]  # rows for the reload check
        check = np.zeros(len(mask), bool)
        check[recent] = True
        if family == "random_forest":
            columns = subsets[name]
            y = targets.loc[mask, f"target_{name}"].to_numpy("float32")
            samples = min(inference.FOREST_MAX_SAMPLES, len(y))
            model = forest.fit(name, selection.load_matrix(FEATURES, columns, mask), y, samples)
            sample = selection.load_matrix(FEATURES, columns, check)
            before = forest.predict(name, model, sample)
            path = folder / f"{name}.joblib"
            forest.save(model, path)
            after = forest.predict(name, forest.load(path), sample)
            entry.update(features=columns, params=forest.PARAMS, max_samples=samples)
            del model
        else:
            epochs = json.loads((ROOT / "models" / "lstm" / f"{name}.json")
                                .read_text(encoding="utf-8"))["best_epoch"]
            scaler = lstm.fit_scaler(arrays, name, mask.reshape(-1, lstm.HORIZONS))
            net, _ = lstm.fit(arrays, name, scaler, mask.reshape(-1, lstm.HORIZONS), epochs)
            meta = {"target": name, "scaler": scaler, "config": lstm.CONFIG, "epochs": epochs,
                    "sequence": list(lstm.SEQUENCE),
                    "horizon": [*arrays.columns, "horizon_fraction"]}
            before = train_lstm.predict_rows(arrays, name, net, scaler, check, "cpu")
            path = folder / f"{name}.pt"
            train_lstm.save(net, meta, path)
            again, stored = train_lstm.load(path, "cpu")
            after = train_lstm.predict_rows(arrays, name, again, stored["scaler"], check, "cpu")
            entry.update(epochs=epochs,
                         scaler_file=path.with_suffix(".json").name,
                         scaler_sha256=inference.digest(path.with_suffix(".json")))
        if not np.array_equal(before, after):
            raise RuntimeError(f"{name}: reloaded model predicts differently")
        entry.update(file=path.name, sha256=inference.digest(path), bytes=path.stat().st_size,
                     reload_parity_rows=len(before),
                     seconds=round(time.perf_counter() - started, 1))
        models[name] = entry
        print(f"{name} ({family}): {entry['training_rows']} rows to {entry['last_label'][:13]}, "
              f"{entry['seconds']} s, {entry['bytes'] / 1e3:.0f} KB", flush=True)
    manifest = {
        "version": version, "cutoff": str(cutoff), "train_start": str(TRAIN_START),
        "built_at": datetime.now(timezone.utc).isoformat(), "models": models,
        "forecast_model": "gfs_seamless", "frozen_evaluation": "docs/evaluation_freeze.json",
        "libraries": {"sklearn": sklearn.__version__, "torch": torch.__version__,
                      "numpy": np.__version__},
        "data_sha256": {f: inference.digest(CSV / f) for f in FILES},
        "holdout_evaluation": "none: trained on all readable history",
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (BUNDLES / "LATEST").write_text(version, encoding="utf-8")
    return folder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args(argv)
    if args.fetch:
        fetch()
    cutoff = pd.Timestamp.now(tz="UTC").floor("h")
    started = time.perf_counter()
    folder = refit(cutoff.strftime("%Y%m%dT%H00Z"), cutoff)
    print(f"bundle {folder.name}: {time.perf_counter() - started:.0f} s, "
          f"peak {peak_memory_mb():.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
