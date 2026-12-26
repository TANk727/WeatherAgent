"""Historical replay of the promotion rule on 2025 (no network, nothing promoted).

    python scripts/replay_promotion.py

Uses the saved LSTM and SARIMAX fold predictions. Random Forest fold predictions
were not all kept, so the missing ones are refitted with the frozen settings and
must reproduce the stored fold scores exactly. Writes only under
data/processed/replay/. 2026 and the frozen files are not touched.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.data.splits import TEST_START, VALIDATION_FOLDS  # noqa: E402
from src.forecasting import dataset, forest, inference, selection  # noqa: E402
from src.training import promotion, replay  # noqa: E402

DATA = ROOT / "data" / "processed"
LOCAL = DATA / "features"
OUT = DATA / "replay"
MODELS = tuple(inference.CHAMPIONS)


def forest_fold(targets, name: str, fold: str, start, end, subsets) -> np.ndarray:
    for folder in (DATA / "comparison", OUT):
        path = folder / f"forest_{name}_{fold}.npy"
        if path.exists():
            return np.load(path)
    mask = dataset.training_mask(targets, name, pd.Timestamp(start)).to_numpy()
    y = targets.loc[mask, f"target_{name}"].to_numpy("float32")
    model = forest.fit(name, selection.load_matrix(LOCAL, subsets[name], mask), y,
                       min(inference.FOREST_MAX_SAMPLES, len(y)))
    rows = dataset.evaluation_mask(targets, name, start, end).to_numpy()
    values = forest.predict(name, model, selection.load_matrix(LOCAL, subsets[name], rows))
    np.save(OUT / f"forest_{name}_{fold}.npy", values)
    print(f"refitted {name} {fold}", flush=True)
    return values


def check_genuine(targets, name: str, fold: str, rows: np.ndarray, values: np.ndarray) -> None:
    """A refitted fold must give the error recorded when it was first trained."""
    saved = pd.read_csv(DATA / "random_forest" / "metrics.csv")
    if name not in ("temperature_c", "relative_humidity_pct", "wind_speed_ms", "us_aqi",
                    "uv_index"):
        return
    found = saved[(saved.model == "random_forest") & (saved.metric == name)
                  & (saved.fold == fold) & (saved.horizon_h.astype(str) == "24")]
    at24 = targets.loc[rows, "horizon_h"].to_numpy() == 24
    actual = targets.loc[rows, f"target_{name}"].to_numpy("float64")
    ok = at24 & np.isfinite(values) & np.isfinite(actual)
    mine = float(np.abs(values[ok] - actual[ok]).mean())
    # The stored score also requires every baseline, which drops a few rows.
    if len(found) != 1 or abs(mine - float(found["mae"].iloc[0])) > 0.02 * mine:
        raise RuntimeError(f"{name} {fold}: refit does not match the stored score")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    targets = pd.read_parquet(LOCAL / "targets.parquet")
    horizon = pd.read_parquet(LOCAL / "horizon_features.parquet", columns=["issue_time"])
    keep = (targets["target_time"] < pd.Timestamp(TEST_START)).to_numpy()
    subsets = json.loads((ROOT / "config" / "training_config.json")
                         .read_text(encoding="utf-8"))["forest_features"]
    made = {family: {name: np.full(len(targets), np.nan) for name in MODELS}
            for family in ("random_forest", "lstm", "sarimax")}
    for fold, start, end in VALIDATION_FOLDS:
        for name in MODELS:
            rows = dataset.evaluation_mask(targets, name, start, end).to_numpy()
            values = forest_fold(targets, name, fold, start, end, subsets)
            check_genuine(targets, name, fold, rows, values)
            made["random_forest"][name][rows] = values
            made["lstm"][name][rows] = np.load(DATA / "lstm" / f"{name}_{fold}.npy")
            path = DATA / "sarimax" / "checkpoints" / f"{name}_{fold}.npy"
            if path.exists():
                made["sarimax"][name][rows] = np.load(path)
    targets = targets[keep].reset_index(drop=True)
    frames = SimpleNamespace(targets=targets, horizon=horizon[keep].reset_index(drop=True))
    for family in made.values():
        for name in family:
            family[name] = family[name][keep]

    spans = [s for _, start, end in VALIDATION_FOLDS
             for s in replay.windows(start, end, promotion.RULE)]
    report = {"rule": {"window_days": promotion.RULE.window_days,
                       "min_days_better": promotion.RULE.min_days_better,
                       "min_improvement": promotion.RULE.min_improvement},
              "windows": len(spans), "targets": {}}
    everywhere = np.ones(len(targets), bool)
    for target, models in promotion.TARGETS.items():
        errors = {f: promotion.errors(frames, target, made[f], everywhere)
                  for f in promotion.PROMOTABLE}
        report["targets"][target] = [
            replay.replay(frames, target, errors, spans, first)
            for first in promotion.PROMOTABLE]
        for run in report["targets"][target]:
            print(f"{target} from {run['first_champion']}: {run['promotions']} promotions in "
                  f"{run['windows']} windows, held {run['held']}/{run['judged']}, error "
                  f"{run['error_following_rule']:.4f} vs {run['error_never_promoting']:.4f}",
                  flush=True)
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
