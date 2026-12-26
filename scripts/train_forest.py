"""Phase 5B: Random Forests on the 2025 folds, then a final fit before 2026.

    python scripts/train_forest.py --benchmark temperature_c
    python scripts/train_forest.py --max-samples 100000
    python scripts/train_forest.py --max-samples 100000 --final-only

Needs build_features.py and run_baselines.py output and requirements-train.txt.
Models and metadata go to models/random_forest/, scores to
data/processed/random_forest/ (both ignored by Git). 2026 is not used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from scripts.run_baselines import peak_memory_mb  # noqa: E402
from src.data.splits import TEST_START, VALIDATION_FOLDS  # noqa: E402
from src.forecasting import baselines, dataset, forest, selection  # noqa: E402

DATA = ROOT / "data" / "processed"
LOCAL = DATA / "features"
OUT = DATA / "random_forest"
MODELS = ROOT / "models" / "random_forest"
# Scored metric -> the models it needs.
SCORED = {"temperature_c": ("temperature_c",), "relative_humidity_pct": ("relative_humidity_pct",),
          "precipitation_mm": ("precipitation_mm",), "rain_occurrence": ("rain_occurrence",),
          "wind_speed_ms": ("wind_speed_ms",), "wind_direction_deg": ("wind_u_ms", "wind_v_ms"),
          "us_aqi": ("us_aqi",), "uv_index": ("uv_index",)}


def score(metric: str, predicted: np.ndarray, actual: np.ndarray, speed: np.ndarray) -> dict:
    if metric == "wind_direction_deg":
        return baselines.direction_scores(predicted, actual, speed)
    return baselines.regression_scores(predicted, actual)


def evaluate(metric: str, rows: pd.DataFrame, predictions: dict, actual: np.ndarray,
             speed: np.ndarray, fold: str) -> list[dict]:
    """Every predictor on identical rows, per horizon (0 = all horizons)."""
    keep = forest.common_rows(predictions, actual)
    horizon = rows["horizon_h"].to_numpy()
    out = []
    for h in (0, *range(1, 25)):
        use = keep & ((horizon == h) | (h == 0))
        for name, values in predictions.items():
            if metric == "rain_occurrence":
                scores = forest.rain_scores(values[use], actual[use])
            else:
                scores = score(metric, values[use], actual[use], speed[use])
            out.append({"model": name, "metric": metric, "fold": fold, "horizon_h": h, **scores})
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", metavar="TARGET", choices=forest.MODEL_TARGETS)
    parser.add_argument("--max-samples", type=int, help="rows drawn per tree")
    parser.add_argument("--final-only", action="store_true",
                        help="keep the fold scores and fit only the saved models")
    args = parser.parse_args(argv)

    subsets = json.loads((DATA / "baselines" / "feature_subsets.json")
                         .read_text(encoding="utf-8"))["subsets"]
    targets = pd.read_parquet(LOCAL / "targets.parquet")

    def matrix(name: str, rows: np.ndarray) -> np.ndarray:
        return selection.load_matrix(LOCAL, subsets[name], rows)

    def train(name: str, cutoff):
        mask = dataset.training_mask(targets, name, cutoff).to_numpy()
        x = matrix(name, mask)
        y = targets.loc[mask, f"target_{name}"].to_numpy("float32")
        samples = min(args.max_samples, len(y)) if args.max_samples else None
        start = time.perf_counter()
        model = forest.fit(name, x, y, samples)
        return model, len(y), round(time.perf_counter() - start, 1)

    if args.benchmark:
        model, n, seconds = train(args.benchmark, pd.Timestamp(VALIDATION_FOLDS[-1][1]))
        forest.save(model, OUT / "benchmark.joblib")
        size = (OUT / "benchmark.joblib").stat().st_size / 1e6
        (OUT / "benchmark.joblib").unlink()
        print(f"{args.benchmark}: {n} rows, max_samples={args.max_samples}, fit {seconds} s, "
              f"{size:.1f} MB compressed, peak {peak_memory_mb():.0f} MB")
        return 0

    reference = baselines.reference_table(
        dataset.read_csv(DATA / "era5_weather_hourly.csv"),
        dataset.read_csv(DATA / "cams_air_quality_hourly.csv"))
    horizon = pd.read_parquet(LOCAL / "horizon_features.parquet")
    OUT.mkdir(parents=True, exist_ok=True)
    scores, timings, started = [], {}, time.perf_counter()
    pooled: dict[str, list] = {}

    for fold, start, end in () if args.final_only else VALIDATION_FOLDS:
        fitted = {}
        for name in forest.MODEL_TARGETS:
            model, n, seconds = train(name, pd.Timestamp(start))
            timings[f"{fold}/{name}"] = {"rows": n, "seconds": seconds}
            mask = dataset.evaluation_mask(targets, name, start, end).to_numpy()
            fitted[name] = (mask, forest.predict(name, model, matrix(name, mask)))
            del model
            print(f"{fold} {name}: {n} rows, {seconds} s", flush=True)
        for metric, needed in SCORED.items():
            mask = fitted[needed[0]][0]
            rows = targets.loc[mask, ["issue_time", "horizon_h", "target_time"]]
            fc = horizon[mask]
            forest.check_availability(rows, fc["fc_lead_day"].to_numpy().astype(int))
            actual = targets.loc[mask, f"target_{metric}"].to_numpy("float64")
            speed = targets.loc[mask, "target_wind_speed_ms"].to_numpy("float64")
            if metric == "wind_direction_deg":
                mine = forest.direction_from(*(fitted[n][1] for n in needed))
            else:
                mine = fitted[needed[0]][1]
            if metric == "rain_occurrence":
                amounts = forest.reference_predictions("precipitation_mm", rows, reference, fc)
                others = {k: np.where(np.isnan(v), np.nan, (v >= 0.1) * 1.0)
                          for k, v in amounts.items()}
            else:
                others = forest.reference_predictions(metric, rows, reference, fc)
            predictions = {"random_forest": mine.astype("float64"), **others}
            scores += evaluate(metric, rows, predictions, actual, speed, fold)
            pooled.setdefault(metric, []).append((rows, predictions, actual, speed))

    for metric, parts in pooled.items():
        rows = pd.concat([p[0] for p in parts])
        predictions = {k: np.concatenate([p[1][k] for p in parts]) for k in parts[0][1]}
        scores += evaluate(metric, rows, predictions, np.concatenate([p[2] for p in parts]),
                           np.concatenate([p[3] for p in parts]), "all")
    if scores:
        pd.DataFrame(scores).to_csv(OUT / "metrics.csv", index=False)
    pooled.clear()

    # Final models, fitted on what was readable before 2026.
    cutoff = pd.Timestamp(TEST_START)
    inputs = {f: hashlib.sha256((LOCAL / f).read_bytes()).hexdigest()
              for f in ("issue_features.parquet", "horizon_features.parquet", "targets.parquet")}
    import sklearn

    for name in forest.MODEL_TARGETS:
        model, n, seconds = train(name, cutoff)
        timings[f"final/{name}"] = {"rows": n, "seconds": seconds}
        path = MODELS / f"{name}.joblib"
        forest.save(model, path)
        mask = ((targets["issue_time"] >= pd.Timestamp(VALIDATION_FOLDS[-1][1]))
                & (targets["target_time"] < cutoff)).to_numpy()
        sample = matrix(name, mask)[::50]
        if not np.array_equal(forest.predict(name, model, sample),
                              forest.predict(name, forest.load(path), sample)):
            raise RuntimeError(f"{name}: reloaded model predicts differently")
        meta = {
            "target": name, "features": subsets[name], "params": forest.PARAMS,
            "max_samples": args.max_samples, "training_rows": n, "cutoff": str(cutoff),
            "fit_seconds": seconds, "model_bytes": path.stat().st_size,
            "sklearn": sklearn.__version__, "numpy": np.__version__,
            "built_at": datetime.now(timezone.utc).isoformat(), "input_sha256": inputs,
            "reload_parity_rows": len(sample),
        }
        path.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        print(f"final {name}: {n} rows, {seconds} s, {path.stat().st_size / 1e6:.1f} MB",
              flush=True)
        del model

    summary = {"total_seconds": round(time.perf_counter() - started),
               "peak_memory_mb": round(peak_memory_mb()), "fits": timings}
    (OUT / "benchmark.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"total {summary['total_seconds']} s, peak {summary['peak_memory_mb']} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
