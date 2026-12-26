"""Phase 5F: score the frozen models on 2026, a retrospective period.

    python scripts/evaluate_2026.py --freeze    # record champions and rules
    python scripts/evaluate_2026.py             # evaluate; refuses if anything changed

The models are the saved final fits (cutoff 2026-01-01). Nothing is fitted,
tuned or selected here. 2026 had been inspected before (EDA, forecast gap), so
it is not unseen data. Output: data/processed/retrospective/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.data.splits import EMBARGO_HOURS, TEST_START, TRAIN_START, VALIDATION_FOLDS  # noqa: E402
from src.forecasting import baselines, dataset, features, forest, selection  # noqa: E402

DATA = ROOT / "data" / "processed"
LOCAL = DATA / "features"
OUT = DATA / "retrospective"
MODELS = ROOT / "models"
FREEZE = ROOT / "docs" / "evaluation_freeze.json"
WET = dataset.WET_MM

METRICS = ("temperature_c", "relative_humidity_pct", "precipitation_mm", "rain_occurrence",
           "wind_speed_ms", "wind_direction_deg", "us_aqi", "uv_index")
RULES = {
    "champions": {
        "temperature_c": "random_forest", "relative_humidity_pct": "lstm",
        "precipitation_mm": "lstm", "rain_occurrence": "random_forest",
        "wind_speed_ms": "lstm", "wind_direction_deg": "lstm", "us_aqi": "lstm",
        "uv_index": "random_forest"},
    "primary_metric": {m: "mae" for m in METRICS} | {
        "precipitation_mm": "rmse", "rain_occurrence": "brier"},
    "rows": "issue time on or after 2026-01-01, label present, and every predictor present",
    "aggregation": "all horizons pooled is primary; +24 h is also reported",
    "simple_baselines": ["persistence", "gfs_forecast", "climatology", "always_zero"],
    "offline_diagnostic_only": ["seasonal_naive"],
    "passes": "champion beats every applicable simple baseline on its primary metric",
    "flag": "primary metric more than 20% worse than in 2025",
    "no_changes": "champions, thresholds (0.5) and models are not changed from 2026 results",
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_files() -> dict:
    paths = [*sorted((MODELS / "random_forest").glob("*.joblib")),
             *sorted(MODELS.glob("lstm/*.pt")), *sorted(MODELS.glob("lstm/*.json")),
             *sorted(MODELS.glob("sarimax/*.json")),
             *[LOCAL / f for f in ("issue_features.parquet", "horizon_features.parquet",
                                   "targets.parquet")],
             Path(__file__)]
    return {str(p.relative_to(ROOT)).replace("\\", "/"): digest(p) for p in paths}


# --- baselines and scores --------------------------------------------------

def climatology(reference: pd.DataFrame, name: str, cutoff, times: pd.DatetimeIndex) -> np.ndarray:
    """Month-by-hour mean of values that were readable at `cutoff`."""
    delay = features.HOUR * baselines.DELAY_HOURS.get(name, baselines.DELAY_HOURS["temperature_c"])
    end = min(cutoff - features.HOUR * (EMBARGO_HOURS + 1), cutoff - delay)
    past = reference.loc[TRAIN_START:end]
    if name == "rain_occurrence":
        rain = past["precipitation_mm"].dropna()
        values = (rain >= WET) * 1.0
    else:
        values = past[name].dropna()
    cells = values.groupby([values.index.month, values.index.hour]).mean()
    wanted = pd.MultiIndex.from_arrays([times.month, times.hour])
    return cells.reindex(wanted).fillna(values.mean()).to_numpy("float64")


def baseline_predictions(metric, rows, fc, reference, cutoff) -> dict:
    target = pd.DatetimeIndex(rows["target_time"])
    source = "precipitation_mm" if metric == "rain_occurrence" else metric
    out = forest.reference_predictions(source, rows, reference, fc)
    if metric == "rain_occurrence":
        out = {k: np.where(np.isnan(v), np.nan, (v >= WET) * 1.0) for k, v in out.items()}
    if metric == "wind_direction_deg":
        u, v = (climatology(reference, n, cutoff, target) for n in ("wind_u_ms", "wind_v_ms"))
        out["climatology"] = forest.direction_from(u, v)
    else:
        out["climatology"] = climatology(reference, metric, cutoff, target)
    if metric in ("precipitation_mm", "rain_occurrence"):
        out["always_zero"] = np.zeros(len(rows))
    return out


def scores(metric: str, model: str, predicted, actual, speed) -> dict:
    if metric == "wind_direction_deg":
        return baselines.direction_scores(predicted, actual, speed)
    if metric != "rain_occurrence":
        return baselines.regression_scores(predicted, actual)
    out = forest.rain_scores(predicted, actual)
    for key in ("precision", "recall", "f1"):
        if np.isnan(out[key]) and out["wet_hours"]:
            out[key] = 0.0
    if model in ("random_forest", "lstm", "climatology") and out["wet_hours"]:
        from sklearn.metrics import average_precision_score

        out["pr_auc"] = float(average_precision_score(actual >= 0.5, predicted))
    if model == "sarimax":
        out["brier"] = np.nan  # it gives no probability
    return out


def score_period(name, targets, horizon, reference, mask, cutoff, predictions) -> list[dict]:
    """Every predictor on identical rows: pooled (horizon 0) and +24 h."""
    out = []
    for metric in METRICS:
        rows = targets.loc[mask[metric], ["issue_time", "horizon_h", "target_time"]]
        fc = horizon[mask[metric]]
        forest.check_availability(rows, fc["fc_lead_day"].to_numpy().astype(int))
        actual = targets.loc[mask[metric], f"target_{metric}"].to_numpy("float64")
        speed = targets.loc[mask[metric], "target_wind_speed_ms"].to_numpy("float64")
        made = {**predictions.get(metric, {}),
                **baseline_predictions(metric, rows, fc, reference, cutoff)}
        keep = forest.common_rows(made, actual)
        for h in (0, 24):
            use = keep & ((rows["horizon_h"].to_numpy() == h) | (h == 0))
            for model, values in made.items():
                out.append({"period": name, "metric": metric, "model": model, "horizon_h": h,
                            **scores(metric, model, values[use], actual[use], speed[use])})
    return out


# --- predictions -----------------------------------------------------------

def predict_2026(targets, horizon, mask) -> dict:
    """Forecasts of the three saved families for every 2026 row, by metric."""
    import torch

    from scripts import train_lstm, train_sarimax

    torch.set_num_threads(4)
    arrays, _ = train_lstm.load_arrays()
    data = train_sarimax.Data()
    end = targets.loc[mask["temperature_c"], "issue_time"].max() + features.HOUR
    made: dict = {}
    for name in forest.MODEL_TARGETS:
        rows = mask[name]
        model = forest.load(MODELS / "random_forest" / f"{name}.joblib")
        columns = json.loads((MODELS / "random_forest" / f"{name}.json")
                             .read_text(encoding="utf-8"))["features"]
        made["random_forest", name] = forest.predict(
            name, model, selection.load_matrix(LOCAL, columns, rows)).astype("float64")
        del model
        net, meta = train_lstm.load(MODELS / "lstm" / f"{name}.pt", "cpu")
        made["lstm", name] = train_lstm.predict_rows(arrays, name, net, meta["scaler"],
                                                     rows, "cpu")
        path = MODELS / "sarimax" / f"{name}.json"
        if path.exists():
            meta = json.loads(path.read_text(encoding="utf-8"))
            made["sarimax", name] = data.predict(name, meta, rows, end)
        print("predicted", name, flush=True)
    out: dict = {}
    for metric in METRICS:
        for family in ("random_forest", "lstm", "sarimax"):
            if metric == "wind_direction_deg":
                value = forest.direction_from(made[family, "wind_u_ms"], made[family, "wind_v_ms"])
            elif metric == "rain_occurrence" and family == "sarimax":
                amount = made[family, "precipitation_mm"]
                value = np.where(np.isnan(amount), np.nan, (amount >= WET) * 1.0)
            else:
                value = made[family, metric]
            out.setdefault(metric, {})[family] = value
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args(argv)

    if args.freeze:
        if FREEZE.exists():
            raise SystemExit(f"already frozen: {FREEZE}")
        FREEZE.write_text(json.dumps({
            "frozen_at": datetime.now(timezone.utc).isoformat(), "rules": RULES,
            "files": frozen_files()}, indent=2) + "\n", encoding="utf-8")
        print("frozen", FREEZE)
        return 0

    frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
    now = frozen_files()
    changed = sorted(k for k in set(now) | set(frozen["files"])
                     if now.get(k) != frozen["files"].get(k))
    if changed or frozen["rules"] != RULES:
        raise SystemExit(f"changed since the freeze: {changed or 'rules'}")

    OUT.mkdir(parents=True, exist_ok=True)
    targets = pd.read_parquet(LOCAL / "targets.parquet")
    horizon = pd.read_parquet(LOCAL / "horizon_features.parquet")
    reference = baselines.reference_table(
        dataset.read_csv(DATA / "era5_weather_hourly.csv"),
        dataset.read_csv(DATA / "cams_air_quality_hourly.csv"))
    u, v = features.wind_components(reference["wind_speed_ms"], reference["wind_direction_deg"])
    reference["wind_u_ms"], reference["wind_v_ms"] = u, v

    def masks(start, end):
        out = {m: dataset.evaluation_mask(targets, m, start, end).to_numpy() for m in METRICS}
        for name in ("wind_u_ms", "wind_v_ms"):
            out[name] = dataset.evaluation_mask(targets, name, start, end).to_numpy()
        return out

    end = targets["target_time"].max() + features.HOUR
    mask = masks(pd.Timestamp(TEST_START), end)
    predictions = predict_2026(targets, horizon, mask)
    cutoff = pd.Timestamp(TEST_START)
    records = score_period("2026", targets, horizon, reference, mask, cutoff, predictions)
    for month in (1, 4, 7, 10):  # quarters of 2026, same forecasts
        start = pd.Timestamp(year=2026, month=month, day=1, tz="UTC")
        stop = start + pd.DateOffset(months=3)
        part, sliced = masks(start, stop), {}
        for metric in METRICS:
            inside = part[metric][mask[metric]]
            sliced[metric] = {k: v[inside] for k, v in predictions[metric].items()}
        records += score_period(f"2026Q{(month + 2) // 3}", targets, horizon, reference, part,
                                cutoff, sliced)
    # 2025 baselines, computed by the same code, fold by fold.
    for fold, start, stop in VALIDATION_FOLDS:
        records += score_period(fold, targets, horizon, reference, masks(start, stop),
                                pd.Timestamp(start), {})
    pd.DataFrame(records).to_csv(OUT / "metrics.csv", index=False)

    # 2025 pooled: models and persistence from the stored scores, climatology redone.
    pooled = {m: {"rows": [], "p": [], "a": [], "s": []} for m in METRICS}
    for fold, start, stop in VALIDATION_FOLDS:
        part = masks(start, stop)
        for metric in METRICS:
            rows = targets.loc[part[metric], ["issue_time", "horizon_h", "target_time"]]
            made = baseline_predictions(metric, rows, horizon[part[metric]], reference,
                                        pd.Timestamp(start))
            pooled[metric]["rows"].append(rows["horizon_h"].to_numpy())
            pooled[metric]["p"].append(made)
            pooled[metric]["a"].append(
                targets.loc[part[metric], f"target_{metric}"].to_numpy("float64"))
            pooled[metric]["s"].append(
                targets.loc[part[metric], "target_wind_speed_ms"].to_numpy("float64"))
    base = []
    for metric, store in pooled.items():
        lead, actual = np.concatenate(store["rows"]), np.concatenate(store["a"])
        speed = np.concatenate(store["s"])
        made = {k: np.concatenate([p[k] for p in store["p"]]) for k in store["p"][0]}
        keep = forest.common_rows(made, actual)
        for h in (0, 24):
            use = keep & ((lead == h) | (h == 0))
            for model, values in made.items():
                base.append({"period": "2025", "metric": metric, "model": model, "horizon_h": h,
                             **scores(metric, model, values[use], actual[use], speed[use])})
    base = pd.DataFrame(base)
    stored = pd.read_csv(DATA / "comparison" / "by_horizon.csv").query(
        "fold == 'all' and horizon_h in (0, 24)")
    both = base.merge(stored, on=["metric", "model", "horizon_h"], suffixes=("", "_s"))
    if not np.allclose(both["mae"].dropna(), both.loc[both["mae"].notna(), "mae_s"]):
        raise RuntimeError("this scorer disagrees with the stored 2025 baselines")
    pd.concat([base, stored[stored.model.isin(["random_forest", "lstm", "sarimax"])]
               .assign(period="2025")[[c for c in base.columns if c in stored or c == "period"]]],
              ignore_index=True).to_csv(OUT / "metrics_2025.csv", index=False)

    unchanged = frozen_files() == frozen["files"]
    (OUT / "run.json").write_text(json.dumps({
        "evaluated_at": datetime.now(timezone.utc).isoformat(), "frozen_at": frozen["frozen_at"],
        "files_unchanged_after": unchanged,
        "first_issue": str(targets.loc[mask["temperature_c"], "issue_time"].min()),
        "last_target": str(targets.loc[mask["temperature_c"], "target_time"].max()),
    }, indent=2), encoding="utf-8")
    print("done; frozen files unchanged:", unchanged)
    return 0


if __name__ == "__main__":
    sys.exit(main())
