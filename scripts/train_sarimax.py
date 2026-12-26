"""Phase 5C: SARIMAX on the 2025 folds, then a final fit before 2026.

    python scripts/train_sarimax.py            # resumes from checkpoints

Needs build_features.py and train_forest.py output (same rows are compared) and
requirements-train.txt. Orders are chosen per target on the last quarter of 2024.
Two processes, one target each. Each fit starts from the previous (earlier) fit
of the same target. Checkpoints are in data/processed/sarimax/checkpoints/;
delete that folder to start again. 2026 is not used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

# One thread each: two processes run side by side.
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from scripts.run_baselines import peak_memory_mb  # noqa: E402
from scripts.train_forest import SCORED, evaluate  # noqa: E402
from src.data.splits import EMBARGO_HOURS, TEST_START, TRAIN_START, VALIDATION_FOLDS  # noqa: E402
from src.forecasting import baselines, dataset, features, forest, sarimax  # noqa: E402

DATA = ROOT / "data" / "processed"
LOCAL = DATA / "features"
OUT = DATA / "sarimax"
MODELS = ROOT / "models" / "sarimax"
# (order, seasonal order): daily shape comes from harmonics, then seasonal ARMA.
CANDIDATES = (((2, 0, 0), (0, 0, 0, 0)), ((2, 0, 1), (0, 0, 0, 0)),
              ((2, 0, 0), (1, 0, 0, 24)), ((1, 0, 1), (1, 0, 1, 24)))
SELECT_START = pd.Timestamp("2024-10-01", tz="UTC")


class Data:
    def __init__(self):
        self.reference = baselines.reference_table(
            dataset.read_csv(DATA / "era5_weather_hourly.csv"),
            dataset.read_csv(DATA / "cams_air_quality_hourly.csv"))
        u, v = features.wind_components(self.reference["wind_speed_ms"],
                                        self.reference["wind_direction_deg"])
        self.reference["wind_u_ms"], self.reference["wind_v_ms"] = u, v
        # Forecast history for hours already observed: the previous_day1 run.
        weather = dataset.weather_inputs(dataset.read_csv(DATA / "forecast_gfs_seamless_hourly.csv"))
        columns = {f"fc_{short}": weather[f"{name}_d1"]
                   for name, short in features.WEATHER_VARS.items()}
        u, v = features.wind_components(columns["fc_wind_speed_ms"],
                                        columns.pop("fc_wind_direction_deg"))
        self.history = pd.DataFrame({**columns, "fc_wind_u_ms": u, "fc_wind_v_ms": v},
                                    index=weather.index)
        self.targets = pd.read_parquet(LOCAL / "targets.parquet")
        self.horizon = pd.read_parquet(LOCAL / "horizon_features.parquet")

    def series(self, name: str, end) -> tuple[pd.DatetimeIndex, np.ndarray, pd.DataFrame]:
        """Hourly values and history exog over [TRAIN_START, end)."""
        times = pd.date_range(TRAIN_START, end - features.HOUR, freq="h")
        return (times, self.reference[name].reindex(times).to_numpy("float64"),
                sarimax.exog(self.history.reindex(times), times, name))

    def fit(self, name: str, cutoff, order, seasonal, warm: dict | None = None) -> dict:
        """Same eligibility as the forests: label readable and past the embargo."""
        delay = features.HOUR * baselines.DELAY_HOURS[label(name)]
        last = min(cutoff - features.HOUR * (EMBARGO_HOURS + 1), cutoff - delay)
        _, y, x = self.series(name, last + features.HOUR)
        start = time.perf_counter()
        usable = warm and (tuple(warm["order"]), tuple(warm["seasonal_order"])) == (
            tuple(order), tuple(seasonal))
        if usable and pd.Timestamp(warm["cutoff"]) >= cutoff:
            raise ValueError("warm start must come from an earlier fit")
        meta = sarimax.fit(y, x, order, seasonal,
                           start_params=warm["params"] if usable else None)
        meta.update(target=name, cutoff=str(cutoff), observations=int((~np.isnan(y)).sum()),
                    fit_seconds=round(time.perf_counter() - start, 1), warm_start=bool(usable))
        return meta

    def predict(self, name: str, meta: dict, mask: np.ndarray, end) -> np.ndarray:
        """Predictions for the masked (T, h) rows."""
        times, y, x = self.series(name, end)
        rows = self.targets[mask]
        delay = baselines.DELAY_HOURS[label(name)]
        newest = times.get_indexer(pd.DatetimeIndex(rows["issue_time"])) - delay
        if (times.get_indexer(pd.DatetimeIndex(rows["issue_time"])) < 0).any():
            raise ValueError("issue time outside the series")
        future = sarimax.exog(self.horizon[mask], pd.DatetimeIndex(rows["target_time"]), name)
        out = sarimax.forecast(meta, y, x, newest, future,
                               delay + rows["horizon_h"].to_numpy().astype(int))
        return sarimax.clip(name, out)


def label(name: str) -> str:
    """The reference column whose publication delay applies."""
    return "temperature_c" if name.startswith("wind_") else name


def checkpoint(name: str) -> Path:
    return OUT / "checkpoints" / f"{name}.json"


def read_state(name: str) -> dict:
    path = checkpoint(name)
    if not path.exists():
        return {"search": [], "folds": {}, "final": None}
    return json.loads(path.read_text(encoding="utf-8"))


def write_state(name: str, state: dict) -> None:
    path = checkpoint(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf-8")
    temporary.replace(path)


def choose(tried: list[dict]) -> dict:
    """Lowest selection MAE among candidates that converged as specified."""
    good = [c for c in tried if c["status"].startswith("converged")]
    if not good:
        raise RuntimeError("no candidate converged")
    return min(good, key=lambda c: c["mae"])


def selection_mask(targets: pd.DataFrame, name: str) -> np.ndarray:
    """Rows of the last quarter of 2024 whose label was readable at the first fold."""
    end = pd.Timestamp(VALIDATION_FOLDS[0][1])
    return ((targets["issue_time"] >= SELECT_START)
            & dataset.training_mask(targets, name, end)).to_numpy()


def search(data: Data, name: str, state: dict) -> None:
    """Score each candidate on the last quarter of 2024, fitted on what preceded it."""
    end = pd.Timestamp(VALIDATION_FOLDS[0][1])
    mask = selection_mask(data.targets, name)
    actual = data.reference[name].reindex(
        pd.DatetimeIndex(data.targets.loc[mask, "target_time"])).to_numpy("float64")
    done = [(c["order"], c["seasonal_order"]) for c in state["search"]]
    for order, seasonal in CANDIDATES:
        if (list(order), list(seasonal)) in done:
            continue
        meta = data.fit(name, SELECT_START, order, seasonal)
        error = np.abs(data.predict(name, meta, mask, end) - actual)
        state["search"].append({
            "order": list(order), "seasonal_order": list(seasonal),
            "mae": float(np.nanmean(error)), "seconds": meta["fit_seconds"],
            "status": meta["status"], "meta": meta})
        write_state(name, state)
        print(f"{name} {order}x{seasonal}: MAE {state['search'][-1]['mae']:.4f}, "
              f"{meta['fit_seconds']} s, {meta['status']}", flush=True)


def run_target(name: str) -> dict:
    """Select, fit every fold and the final model for one target."""
    started = time.perf_counter()
    data, state = Data(), read_state(name)
    search(data, name, state)
    best = choose(state["search"])
    order, seasonal = best["order"], best["seasonal_order"]
    previous = best.get("meta")
    for fold, start, end in VALIDATION_FOLDS:
        saved = OUT / "checkpoints" / f"{name}_{fold}.npy"
        if fold in state["folds"] and saved.exists():
            previous = state["folds"][fold]
            continue
        previous = data.fit(name, pd.Timestamp(start), order, seasonal, previous)
        mask = dataset.evaluation_mask(data.targets, name, start, end).to_numpy()
        np.save(saved, data.predict(name, previous, mask, end))
        state["folds"][fold] = previous
        write_state(name, state)
        print(f"{fold} {name}: {previous['fit_seconds']} s, {previous['status']}", flush=True)

    path = MODELS / f"{name}.json"
    if not (state["final"] and path.exists()):
        import statsmodels

        meta = data.fit(name, pd.Timestamp(TEST_START), order, seasonal, previous)
        meta.update(
            statsmodels=statsmodels.__version__, built_at=datetime.now(timezone.utc).isoformat(),
            selection_mae=best["mae"],
            input_sha256={f: hashlib.sha256((DATA / f).read_bytes()).hexdigest() for f in
                          ("era5_weather_hourly.csv", "cams_air_quality_hourly.csv",
                           "forecast_gfs_seamless_hourly.csv")})
        _, start, end = VALIDATION_FOLDS[-1]
        mask = dataset.evaluation_mask(data.targets, name, start, end).to_numpy()
        before = data.predict(name, meta, mask, end)
        MODELS.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(meta), encoding="utf-8")
        after = data.predict(name, json.loads(path.read_text(encoding="utf-8")), mask, end)
        if not np.array_equal(before, after, equal_nan=True):
            raise RuntimeError(f"{name}: reloaded model predicts differently")
        meta["reload_parity_rows"] = int(mask.sum())
        path.write_text(json.dumps(meta), encoding="utf-8")
        state["final"] = meta
        print(f"final {name}: {meta['fit_seconds']} s, {meta['status']}", flush=True)
    state["peak_memory_mb"] = round(peak_memory_mb())
    state["seconds"] = state.get("seconds", 0) + round(time.perf_counter() - started)
    write_state(name, state)
    return state


def reselect(name: str) -> dict:
    """Rescore the candidates on readable labels only. No fold or final fit changes.

    Stored candidate parameters are reused; a candidate saved without them is
    fitted again, exactly as in `search`.
    """
    data, state = Data(), read_state(name)
    end = pd.Timestamp(VALIDATION_FOLDS[0][1])
    mask = selection_mask(data.targets, name)
    actual = data.reference[name].reindex(
        pd.DatetimeIndex(data.targets.loc[mask, "target_time"])).to_numpy("float64")
    tried, refitted = [], 0
    for candidate in state["search"]:
        meta = candidate.get("meta")
        if meta is None:
            meta = data.fit(name, SELECT_START, candidate["order"], candidate["seasonal_order"])
            refitted += 1
        error = np.abs(data.predict(name, meta, mask, end) - actual)
        tried.append({"order": candidate["order"], "seasonal_order": candidate["seasonal_order"],
                      "mae": float(np.nanmean(error)), "leaky_mae": candidate["mae"],
                      "status": meta["status"]})
    best = choose(tried)
    before = choose(state["search"])
    return {"rows": int(mask.sum()), "refitted_candidates": refitted, "candidates": tried,
            "order": best["order"], "seasonal_order": best["seasonal_order"],
            "changed": (best["order"], best["seasonal_order"])
            != (before["order"], before["seasonal_order"])}


def score(names: list[str]) -> pd.DataFrame:
    """SARIMAX and the baselines on the forests' rows, per fold and pooled."""
    data = Data()
    scores, pooled = [], {}
    for fold, start, end in VALIDATION_FOLDS:
        made = {}
        for name in names:
            mask = dataset.evaluation_mask(data.targets, name, start, end).to_numpy()
            made[name] = (mask, np.load(OUT / "checkpoints" / f"{name}_{fold}.npy"))
        for metric in SCORED:
            source = "precipitation_mm" if metric == "rain_occurrence" else SCORED[metric][0]
            mask = made[source][0]
            rows = data.targets.loc[mask, ["issue_time", "horizon_h", "target_time"]]
            fc = data.horizon[mask]
            forest.check_availability(rows, fc["fc_lead_day"].to_numpy().astype(int))
            actual = data.targets.loc[mask, f"target_{metric}"].to_numpy("float64")
            speed = data.targets.loc[mask, "target_wind_speed_ms"].to_numpy("float64")
            if metric == "wind_direction_deg":
                mine = forest.direction_from(made["wind_u_ms"][1], made["wind_v_ms"][1])
            else:
                mine = made[source][1]
            if metric == "rain_occurrence":  # yes/no from the amount; no probability
                mine = np.where(np.isnan(mine), np.nan, (mine >= dataset.WET_MM) * 1.0)
                amounts = forest.reference_predictions("precipitation_mm", rows,
                                                       data.reference, fc)
                others = {k: np.where(np.isnan(v), np.nan, (v >= dataset.WET_MM) * 1.0)
                          for k, v in amounts.items()}
            else:
                others = forest.reference_predictions(metric, rows, data.reference, fc)
            predictions = {"sarimax": mine, **others}
            scores += evaluate(metric, rows, predictions, actual, speed, fold)
            pooled.setdefault(metric, []).append((rows, predictions, actual, speed))
    for metric, parts in pooled.items():
        rows = pd.concat([p[0] for p in parts])
        predictions = {k: np.concatenate([p[1][k] for p in parts]) for k in parts[0][1]}
        scores += evaluate(metric, rows, predictions, np.concatenate([p[2] for p in parts]),
                           np.concatenate([p[3] for p in parts]), "all")
    table = pd.DataFrame(scores)
    table.loc[(table.model == "sarimax") & (table.metric == "rain_occurrence"), "brier"] = np.nan
    return table


def with_forest(table: pd.DataFrame) -> pd.DataFrame:
    """Add the forests' scores, after checking both were scored on the same rows."""
    other = pd.read_csv(ROOT / "data" / "processed" / "random_forest" / "metrics.csv")
    keys = ["model", "metric", "fold", "horizon_h"]
    shared = table[table.model != "sarimax"].merge(other, on=keys, suffixes=("", "_rf"))
    mine = table[table.model == "sarimax"].merge(
        other[other.model == "random_forest"], on=keys[1:], suffixes=("", "_rf"))
    for frame in (shared, mine):
        if not len(frame) or (frame["n"] != frame["n_rf"]).any():
            raise RuntimeError("rows differ from the Random Forest evaluation")
    for column in ("mae", "brier"):
        if not np.allclose(shared[column], shared[f"{column}_rf"], equal_nan=True):
            raise RuntimeError("baseline scores differ from the Random Forest evaluation")
    return pd.concat([table, other[other.model == "random_forest"]], ignore_index=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reselect", action="store_true",
                        help="recheck the order choice without refitting folds")
    args = parser.parse_args(argv)
    names = [n for n in forest.MODEL_TARGETS if n != "rain_occurrence"]
    if args.reselect:
        with ProcessPoolExecutor(max_workers=2) as pool:
            found = dict(zip(names, pool.map(reselect, names)))
        (OUT / "reselection.json").write_text(json.dumps(found, indent=2), encoding="utf-8")
        for name, result in found.items():
            print(f"{name}: {result['order']}x{result['seasonal_order']} "
                  f"changed={result['changed']} refitted={result['refitted_candidates']}")
        return 0
    started = time.perf_counter()
    states = {}
    with ProcessPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(run_target, name): name for name in names}
        for future in as_completed(futures):
            states[futures[future]] = future.result()
    with_forest(score(names)).to_csv(OUT / "metrics.csv", index=False)
    summary = {
        "wall_seconds_this_run": round(time.perf_counter() - started),
        "targets": {n: {
            "order": s["final"]["order"], "seasonal_order": s["final"]["seasonal_order"],
            "status": [c["status"] for c in s["folds"].values()] + [s["final"]["status"]],
            "candidates": [{k: v for k, v in c.items() if k != "meta"} for c in s["search"]],
            "seconds": s["seconds"], "peak_memory_mb": s["peak_memory_mb"],
            "model_bytes": (MODELS / f"{n}.json").stat().st_size} for n, s in states.items()},
    }
    (OUT / "benchmark.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"total {summary['wall_seconds_this_run']} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
