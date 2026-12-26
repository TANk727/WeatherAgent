"""Phase 5D: LSTM on the 2025 folds, then a final fit before 2026.

    python scripts/train_lstm.py --benchmark temperature_c
    python scripts/train_lstm.py                # resumes from saved models

Needs build_features.py, train_forest.py and train_sarimax.py output (the same
rows are compared) and requirements-train.txt. For each cutoff the epoch count
comes from early stopping on the last 90 days before it; the model is then
refitted on everything readable at the cutoff. 2026 is not used.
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
from scripts.train_forest import SCORED, evaluate  # noqa: E402
from src.data.splits import TEST_START, VALIDATION_FOLDS  # noqa: E402
from src.forecasting import baselines, dataset, forest, lstm  # noqa: E402

DATA = ROOT / "data" / "processed"
LOCAL = DATA / "features"
OUT = DATA / "lstm"
MODELS = ROOT / "models" / "lstm"
INPUTS = ("issue_features.parquet", "horizon_features.parquet", "targets.parquet")


def load_arrays() -> tuple[lstm.Arrays, pd.DataFrame]:
    horizon = pd.read_parquet(LOCAL / "horizon_features.parquet")
    issue = pd.read_parquet(LOCAL / "issue_features.parquet", columns=list(lstm.SEQUENCE))
    targets = pd.read_parquet(LOCAL / "targets.parquet")
    return lstm.Arrays(issue, horizon, targets), horizon


def inner_masks(arrays: lstm.Arrays, name: str, cutoff) -> tuple[np.ndarray, np.ndarray]:
    """Train and early-stopping rows, both readable at the outer cutoff.

    Training labels were readable before the inner period began.
    """
    start = cutoff - pd.Timedelta(days=lstm.CONFIG["inner_validation_days"])
    after = (arrays.times >= start)[:, None]
    return arrays.training(name, start), arrays.training(name, cutoff) & after


def train(arrays: lstm.Arrays, name: str, cutoff, device: str, epochs: int | None = None):
    """(net, scaler, meta) for a model fitted with what was readable at `cutoff`."""
    started = time.perf_counter()
    inner, validation = inner_masks(arrays, name, cutoff)
    scaler = lstm.fit_scaler(arrays, name, inner)
    _, chosen = lstm.fit(arrays, name, scaler, inner, epochs or lstm.CONFIG["max_epochs"],
                         validation, device)
    selected = time.perf_counter() - started
    everything = arrays.training(name, cutoff)
    scaler = lstm.fit_scaler(arrays, name, everything)
    net, refit = lstm.fit(arrays, name, scaler, everything, chosen["best_epoch"], device=device)
    meta = {"target": name, "cutoff": str(cutoff), "best_epoch": chosen["best_epoch"],
            "inner_epochs_run": chosen["epochs_run"], "inner_history": chosen["history"],
            "inner_issues": len(arrays.issues(inner)),
            "validation_issues": len(arrays.issues(validation)),
            "training_issues": len(arrays.issues(everything)),
            "training_rows": int(everything.sum()), "scaler": scaler,
            "selection_seconds": round(selected, 1),
            "seconds": round(time.perf_counter() - started, 1),
            "refit_seconds": round(time.perf_counter() - started - selected, 1)}
    return net, scaler, meta


def rows_of(arrays: lstm.Arrays, name: str, start, end) -> np.ndarray:
    return dataset.evaluation_mask(arrays.targets, name, start, end).to_numpy()


def predict_rows(arrays, name, net, scaler, mask: np.ndarray, device: str) -> np.ndarray:
    """Predictions for the masked (T, h) rows, in table order."""
    wanted = mask.reshape(-1, lstm.HORIZONS)
    issues = np.flatnonzero(wanted.any(axis=1))
    return lstm.predict(net, arrays, name, scaler, issues, device)[wanted[issues]]


def save(net, meta: dict, path: Path) -> None:
    import torch

    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(net.state_dict(), path)
    path.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")


def load(path: Path, device: str):
    """(net, meta). Only tensors are read from the weights file."""
    import torch

    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    width = len(meta["scaler"]["horizon"][0])
    net = lstm.build(width, meta["config"]["hidden"]).to(device)
    net.load_state_dict(torch.load(path, map_location=device, weights_only=True))
    return net, meta


def score(arrays: lstm.Arrays, horizon: pd.DataFrame, names) -> pd.DataFrame:
    """LSTM and the baselines on the forests' rows, per fold and pooled."""
    reference = baselines.reference_table(
        dataset.read_csv(DATA / "era5_weather_hourly.csv"),
        dataset.read_csv(DATA / "cams_air_quality_hourly.csv"))
    targets = arrays.targets
    scores, pooled = [], {}
    for fold, start, end in VALIDATION_FOLDS:
        made = {n: (rows_of(arrays, n, start, end), np.load(OUT / f"{n}_{fold}.npy"))
                for n in names}
        for metric, needed in SCORED.items():
            mask = made[needed[0]][0]
            rows = targets.loc[mask, ["issue_time", "horizon_h", "target_time"]]
            fc = horizon[mask]
            forest.check_availability(rows, fc["fc_lead_day"].to_numpy().astype(int))
            actual = targets.loc[mask, f"target_{metric}"].to_numpy("float64")
            speed = targets.loc[mask, "target_wind_speed_ms"].to_numpy("float64")
            if metric == "wind_direction_deg":
                mine = forest.direction_from(*(made[n][1] for n in needed))
            else:
                mine = made[needed[0]][1]
            if metric == "rain_occurrence":
                amounts = forest.reference_predictions("precipitation_mm", rows, reference, fc)
                others = {k: np.where(np.isnan(v), np.nan, (v >= dataset.WET_MM) * 1.0)
                          for k, v in amounts.items()}
            else:
                others = forest.reference_predictions(metric, rows, reference, fc)
            predictions = {"lstm": mine, **others}
            scores += evaluate(metric, rows, predictions, actual, speed, fold)
            pooled.setdefault(metric, []).append((rows, predictions, actual, speed))
    for metric, parts in pooled.items():
        rows = pd.concat([p[0] for p in parts])
        predictions = {k: np.concatenate([p[1][k] for p in parts]) for k in parts[0][1]}
        scores += evaluate(metric, rows, predictions, np.concatenate([p[2] for p in parts]),
                           np.concatenate([p[3] for p in parts]), "all")
    return pd.DataFrame(scores)


def with_others(table: pd.DataFrame) -> pd.DataFrame:
    """Add Random Forest and SARIMAX, after checking the rows are the same."""
    keys = ["model", "metric", "fold", "horizon_h"]
    out = [table]
    for folder, model in (("random_forest", "random_forest"), ("sarimax", "sarimax")):
        other = pd.read_csv(DATA / folder / "metrics.csv")
        shared = table[table.model != "lstm"].merge(other, on=keys, suffixes=("", "_o"))
        mine = table[table.model == "lstm"].merge(
            other[other.model == model], on=keys[1:], suffixes=("", "_o"))
        for frame in (shared, mine):
            if not len(frame) or (frame["n"] != frame["n_o"]).any():
                raise RuntimeError(f"rows differ from the {model} evaluation")
        if not np.allclose(shared["mae"], shared["mae_o"], equal_nan=True):
            raise RuntimeError(f"baseline scores differ from the {model} evaluation")
        out.append(other[other.model == model])
    return pd.concat(out, ignore_index=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", metavar="TARGET", choices=forest.MODEL_TARGETS)
    parser.add_argument("--epochs", type=int, default=3, help="benchmark epochs")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args(argv)

    import torch

    torch.set_num_threads(args.threads)
    device = lstm.device_for(args.device)
    started = time.perf_counter()
    arrays, horizon = load_arrays()

    if args.benchmark:
        loaded = time.perf_counter() - started
        cutoff = pd.Timestamp(TEST_START)
        _, _, meta = train(arrays, args.benchmark, cutoff, device, args.epochs)
        per_inner = meta["selection_seconds"] / meta["inner_epochs_run"]
        per_refit = meta["refit_seconds"] / meta["best_epoch"]
        print(f"{args.benchmark} on {device}, {args.threads} threads: load {loaded:.1f} s; "
              f"inner {meta['inner_issues']} issues, {per_inner:.2f} s/epoch; refit "
              f"{meta['training_issues']} issues, {per_refit:.2f} s/epoch; "
              f"peak {peak_memory_mb():.0f} MB")
        for entry in meta["inner_history"]:
            print(entry)
        return 0

    OUT.mkdir(parents=True, exist_ok=True)
    inputs = {f: hashlib.sha256((LOCAL / f).read_bytes()).hexdigest() for f in INPUTS}
    names = forest.MODEL_TARGETS
    plan = [(fold, start, end) for fold, start, end in VALIDATION_FOLDS]
    plan.append(("final", TEST_START, None))
    for fold, start, end in plan:
        for name in names:
            path = MODELS / (f"{name}.pt" if fold == "final" else f"{name}_{fold}.pt")
            saved = OUT / f"{name}_{fold}.npy"
            if path.with_suffix(".json").exists() and (fold == "final" or saved.exists()):
                continue
            net, scaler, meta = train(arrays, name, pd.Timestamp(start), device)
            meta.update(config=lstm.CONFIG, sequence=list(lstm.SEQUENCE),
                        horizon=[*arrays.columns, "horizon_fraction"], device=device,
                        threads=args.threads, torch=torch.__version__, input_sha256=inputs,
                        built_at=datetime.now(timezone.utc).isoformat())
            if fold == "final":
                _, first, last = VALIDATION_FOLDS[-1]
                mask = rows_of(arrays, name, first, last)
                before = predict_rows(arrays, name, net, scaler, mask, device)
                meta["reload_parity_rows"] = int(mask.sum())
                save(net, meta, path)
                again, stored = load(path, device)
                after = predict_rows(arrays, name, again, stored["scaler"], mask, device)
                if not np.array_equal(before, after):
                    path.with_suffix(".json").unlink()
                    raise RuntimeError(f"{name}: reloaded model predicts differently")
            else:
                mask = rows_of(arrays, name, start, end)
                np.save(saved, predict_rows(arrays, name, net, scaler, mask, device))
                save(net, meta, path)
            print(f"{fold} {name}: {meta['best_epoch']} epochs "
                  f"({meta['inner_epochs_run']} tried), {meta['seconds']} s", flush=True)

    with_others(score(arrays, horizon, names)).to_csv(OUT / "metrics.csv", index=False)
    summary = {"wall_seconds_this_run": round(time.perf_counter() - started),
               "peak_memory_mb": round(peak_memory_mb()), "device": device,
               "model_bytes": sum((MODELS / f"{n}.pt").stat().st_size for n in names)}
    (OUT / "benchmark.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
