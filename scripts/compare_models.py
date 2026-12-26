"""Phase 5E: compare the saved Random Forest, SARIMAX and LSTM results.

    python scripts/compare_models.py          # offline, from saved results
    python scripts/compare_models.py --live   # also forecast the current hour

Needs the output of the three training scripts. No model is selected or tuned on
2026. Forest fold forecasts were not saved, so the two rainfall forests are
refitted per fold (same seed; their scores must equal the stored ones).
Output: data/processed/comparison/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.data.splits import EMBARGO_HOURS, TEST_START, VALIDATION_FOLDS  # noqa: E402
from src.forecasting import baselines, dataset, features, forest, lstm, selection  # noqa: E402

DATA = ROOT / "data" / "processed"
LOCAL = DATA / "features"
OUT = DATA / "comparison"
MODELS = ROOT / "models"
WET = dataset.WET_MM
THRESHOLDS = np.round(np.arange(0.02, 0.81, 0.02), 2)
BINS = (("0.1-1 mm", WET, 1.0), ("1-5 mm", 1.0, 5.0), ("5+ mm", 5.0, np.inf))


# --- integrity -------------------------------------------------------------

def check_partitions(targets: pd.DataFrame) -> int:
    """Every training partition was readable at its cutoff and precedes it."""
    checked = 0
    cutoffs = [start for _, start, _ in VALIDATION_FOLDS] + [TEST_START]
    days = pd.Timedelta(days=lstm.CONFIG["inner_validation_days"])
    for name in forest.MODEL_TARGETS:
        delay = dataset.LABEL_DELAY[name]
        for cutoff in map(pd.Timestamp, cutoffs):
            for moment in (cutoff, cutoff - days):  # outer and LSTM inner training
                times = targets.loc[dataset.training_mask(targets, name, moment), "target_time"]
                if not (times.max() + delay <= moment
                        and times.max() < moment - pd.Timedelta(hours=EMBARGO_HOURS)
                        and times.max() < pd.Timestamp(TEST_START)):
                    raise RuntimeError(f"{name}: training rows leak past {moment}")
                checked += 1
    return checked


def check_scalers(arrays) -> int:
    """Each LSTM scaler equals one recomputed from its own training partition."""
    checked = 0
    for path in sorted((MODELS / "lstm").glob("*.json")):
        meta = json.loads(path.read_text(encoding="utf-8"))
        mask = arrays.training(meta["target"], pd.Timestamp(meta["cutoff"]))
        again = lstm.fit_scaler(arrays, meta["target"], mask)
        for key in ("sequence", "horizon", "target"):
            if not np.allclose(np.asarray(again[key]), np.asarray(meta["scaler"][key])):
                raise RuntimeError(f"{path.stem}: {key} scaling is not from its partition")
        checked += 1
    return checked


def check_features(weather: pd.DataFrame, air: pd.DataFrame, stored: pd.DataFrame,
                   moments) -> int:
    """Issue features do not change when everything after T (CAMS: T-24) is removed."""
    for moment in moments:
        cut = features.issue_features(
            weather.loc[:moment],
            air.loc[:moment - features.HOUR * features.AIR_DELAY_HOURS],
            pd.DatetimeIndex([moment]))
        if not np.allclose(cut.to_numpy(), stored.loc[[moment], cut.columns].to_numpy(),
                           equal_nan=True):
            raise RuntimeError(f"features at {moment} use later values")
    return len(moments)


# --- rainfall --------------------------------------------------------------

def forest_rain(targets: pd.DataFrame) -> dict:
    """Refit the two rainfall forests per fold and check the stored scores."""
    subsets = json.loads((DATA / "baselines" / "feature_subsets.json")
                         .read_text(encoding="utf-8"))["subsets"]
    stored = pd.read_csv(DATA / "random_forest" / "metrics.csv")
    out = {}
    for name, column in (("rain_occurrence", "brier"), ("precipitation_mm", "mae")):
        for fold, start, end in VALIDATION_FOLDS:
            path = OUT / f"forest_{name}_{fold}.npy"
            rows = dataset.evaluation_mask(targets, name, start, end).to_numpy()
            if not path.exists():
                train = dataset.training_mask(targets, name, pd.Timestamp(start)).to_numpy()
                y = targets.loc[train, f"target_{name}"].to_numpy("float32")
                model = forest.fit(name, selection.load_matrix(LOCAL, subsets[name], train), y,
                                   min(100_000, len(y)))
                np.save(path, forest.predict(
                    name, model, selection.load_matrix(LOCAL, subsets[name], rows)))
            out[name, fold] = np.load(path)
            actual = targets.loc[rows, f"target_{name}"].to_numpy("float64")
            score = (np.mean((out[name, fold] - actual) ** 2) if column == "brier"
                     else np.abs(out[name, fold] - actual).mean())
            saved = stored.query("model == 'random_forest' and metric == @name "
                                 "and fold == @fold and horizon_h == 0")[column].item()
            # The stored score uses rows every predictor has; here that is all of them.
            if not np.isclose(score, saved, rtol=1e-6):
                raise RuntimeError(f"forest {name} {fold}: {score} differs from stored {saved}")
    return out


def rain_table(targets: pd.DataFrame, horizon: pd.DataFrame, reference: pd.DataFrame) -> dict:
    """Per source: probability (or 0/1) and amount for every validation row."""
    forests = forest_rain(targets)
    frames, chance, amount = [], {}, {}
    for fold, start, end in VALIDATION_FOLDS:
        mask = dataset.evaluation_mask(targets, "precipitation_mm", start, end).to_numpy()
        if not np.array_equal(
                mask, dataset.evaluation_mask(targets, "rain_occurrence", start, end)):
            raise RuntimeError("rain and rainfall rows differ")
        rows = targets.loc[mask, ["issue_time", "horizon_h", "target_time"]].copy()
        rows["fold"] = fold
        rows["actual_mm"] = targets.loc[mask, "target_precipitation_mm"].astype("float64")
        frames.append(rows)
        train = dataset.training_mask(targets, "rain_occurrence", pd.Timestamp(start))
        past = targets.loc[train]
        month = past["target_time"].dt.month
        wet, mm = past["target_rain_occurrence"], past["target_precipitation_mm"]
        by_month = wet.groupby(month).mean()
        local = rows["target_time"].dt.month
        add = lambda store, key, value: store.setdefault(key, []).append(value)  # noqa: E731
        add(chance, "random_forest", forests["rain_occurrence", fold])
        add(amount, "random_forest", forests["precipitation_mm", fold])
        add(chance, "lstm", np.load(DATA / "lstm" / f"rain_occurrence_{fold}.npy"))
        add(amount, "lstm", np.load(DATA / "lstm" / f"precipitation_mm_{fold}.npy"))
        mine = np.load(DATA / "sarimax" / "checkpoints" / f"precipitation_mm_{fold}.npy")
        add(amount, "sarimax", mine)
        add(chance, "sarimax", (mine >= WET) * 1.0)
        fc = horizon[mask]
        made = forest.reference_predictions("precipitation_mm", rows, reference, fc)
        for key in ("gfs_forecast", "persistence"):
            add(amount, key, made[key])
            add(chance, key, (made[key] >= WET) * 1.0)
        add(amount, "always_zero", np.zeros(len(rows)))
        add(chance, "always_zero", np.zeros(len(rows)))
        add(chance, "climatology", np.full(len(rows), wet.mean()))
        add(amount, "climatology", np.full(len(rows), mm.mean()))
        add(chance, "monthly_climatology", local.map(by_month).fillna(wet.mean()).to_numpy())
        add(amount, "monthly_climatology",
            local.map(mm.groupby(month).mean()).fillna(mm.mean()).to_numpy())
    return {"rows": pd.concat(frames, ignore_index=True),
            "chance": {k: np.concatenate(v) for k, v in chance.items()},
            "amount": {k: np.concatenate(v) for k, v in amount.items()}}


def yes_no(chance: np.ndarray, wet: np.ndarray, threshold) -> dict:
    said = chance >= threshold
    hits, n_said, n_wet = int((said & wet).sum()), int(said.sum()), int(wet.sum())
    return {"precision": hits / n_said if n_said else 0.0,
            "recall": hits / n_wet if n_wet else 0.0,
            "f1": 2 * hits / (n_said + n_wet) if n_said + n_wet else 0.0}


def rain_scores(chance: np.ndarray, amount: np.ndarray, actual: np.ndarray) -> dict:
    from sklearn.metrics import average_precision_score

    wet = actual >= WET
    error = amount - actual
    out = {**yes_no(chance, wet, 0.5), "pr_auc": float(average_precision_score(wet, chance)),
           "brier": float(((chance - wet) ** 2).mean()), "mae": float(np.abs(error).mean()),
           "rmse": float(np.sqrt((error ** 2).mean())),
           "wet_mae": float(np.abs(error[wet]).mean()), "wet_bias": float(error[wet].mean())}
    for label, low, high in BINS:
        inside = (actual >= low) & (actual < high)
        out[f"mae {label}"] = float(np.abs(error[inside]).mean()) if inside.any() else np.nan
        out[f"hours {label}"] = int(inside.sum())
    return out


def earlier(rows: pd.DataFrame, start) -> np.ndarray:
    """Validation rows of earlier folds whose label was readable at `start`."""
    times = rows["target_time"]
    return ((times < start - pd.Timedelta(hours=EMBARGO_HOURS))
            & (times + dataset.LABEL_DELAY["rain_occurrence"] <= start)).to_numpy()


def pick_threshold(chance: np.ndarray, wet: np.ndarray) -> float:
    """Highest F1; ties go to the higher threshold (fewer alarms)."""
    scores = [yes_no(chance, wet, t)["f1"] for t in THRESHOLDS]
    return float(THRESHOLDS[len(scores) - 1 - int(np.argmax(scores[::-1]))])


def thresholds(table: dict) -> dict:
    """Threshold from earlier folds only, scored on 2025 Q2-Q4."""
    rows = table["rows"]
    actual, wet = rows["actual_mm"].to_numpy(), rows["actual_mm"].to_numpy() >= WET
    later = (rows["fold"] != VALIDATION_FOLDS[0][0]).to_numpy()
    out = {}
    for model in ("lstm", "random_forest"):
        chance, chosen, said = table["chance"][model], {}, np.zeros(len(rows), bool)
        for fold, start, _ in VALIDATION_FOLDS[1:]:
            past = earlier(rows, pd.Timestamp(start))
            chosen[fold] = pick_threshold(chance[past], wet[past])
            here = (rows["fold"] == fold).to_numpy()
            said[here] = chance[here] >= chosen[fold]
        gated = np.where(said, table["amount"][model], 0.0)
        out[model] = {
            "chosen": chosen,
            "at_0.5": yes_no(chance[later], wet[later], 0.5),
            "at_chosen": yes_no(said[later] * 1.0, wet[later], 0.5),
            # Two-stage: the amount only where the classifier says rain.
            "amount": {key: {"mae": float(np.abs(v - actual[later]).mean()),
                             "rmse": float(np.sqrt(((v - actual[later]) ** 2).mean()))}
                       for key, v in (("direct", table["amount"][model][later]),
                                      ("gated", gated[later]),
                                      ("zero", np.zeros(int(later.sum()))))},
        }
    return out


def rainfall(targets, horizon, reference) -> dict:
    table = rain_table(targets, horizon, reference)
    rows = table["rows"]
    actual = rows["actual_mm"].to_numpy()
    at24 = (rows["horizon_h"] == 24).to_numpy()
    scores = {}
    for label, use in (("all", np.ones(len(rows), bool)), ("h24", at24)):
        scores[label] = {m: rain_scores(table["chance"][m][use], table["amount"][m][use],
                                        actual[use]) for m in table["chance"]}
    wet_hours = {}
    for fold, start, end in VALIDATION_FOLDS:
        train = dataset.training_mask(targets, "rain_occurrence", pd.Timestamp(start))
        wet = targets["target_rain_occurrence"] == 1
        wet_hours[fold] = {
            "training": int(targets.loc[train & wet, "target_time"].nunique()),
            "validation": int(rows.loc[(rows["fold"] == fold) & (rows["actual_mm"] >= WET),
                                       "target_time"].nunique())}
    return {"scores": scores, "thresholds": thresholds(table), "distinct_wet_hours": wet_hours}


# --- training curves, stability, cost --------------------------------------

def curves(arrays, names=("us_aqi", "uv_index")) -> list[dict]:
    """LSTM inner losses, with the loss of always predicting the training mean."""
    out = []
    days = pd.Timedelta(days=lstm.CONFIG["inner_validation_days"])
    for path in sorted((MODELS / "lstm").glob("*.json")):
        meta = json.loads(path.read_text(encoding="utf-8"))
        name = meta["target"]
        if name not in names:
            continue
        cutoff = pd.Timestamp(meta["cutoff"])
        inner = arrays.training(name, cutoff - days)
        validation = arrays.training(name, cutoff) & (arrays.times >= cutoff - days)[:, None]
        labels = arrays.labels(name)
        mean, std = labels[inner].mean(), labels[inner].std()
        history = meta["inner_history"]
        out.append({
            "fit": path.stem, "best_epoch": meta["best_epoch"],
            "epochs_run": meta["inner_epochs_run"],
            "train_first": history[0]["train_loss"], "train_last": history[-1]["train_loss"],
            "validation_first": history[0]["validation_loss"],
            "validation_best": min(e["validation_loss"] for e in history),
            "validation_last": history[-1]["validation_loss"],
            "predict_mean": float((((labels[validation] - mean) / std) ** 2).mean())})
    return out


def stability(table: pd.DataFrame) -> dict:
    """Per metric and model: pooled MAE (Brier for rain) over all horizons and folds."""
    out = {}
    for metric, part in table.groupby("metric"):
        column = "brier" if metric == "rain_occurrence" else "mae"
        overall = part[part.horizon_h == 0].pivot_table(index="model", columns="fold",
                                                        values=column)
        by_horizon = part[(part.fold == "all") & (part.horizon_h > 0)].pivot_table(
            index="horizon_h", columns="model", values=column)
        out[metric] = {
            model: {"all": float(row["all"]),
                    "folds": [float(row[f]) for f, _, _ in VALIDATION_FOLDS],
                    "horizons_best": int((by_horizon[model] <= by_horizon.drop(
                        columns="seasonal_naive").min(axis=1) + 1e-12).sum())}
            for model, row in overall.iterrows() if model != "seasonal_naive"}
    return out


# --- inference -------------------------------------------------------------

class Final:
    """The saved final models, and one 24-hour forecast from input tables."""

    def __init__(self):
        import torch

        from scripts import train_lstm, train_sarimax

        torch.set_num_threads(1)
        self.sarimax_data = train_sarimax.Data()
        self.forests = {n: (forest.load(MODELS / "random_forest" / f"{n}.joblib"), json.loads(
            (MODELS / "random_forest" / f"{n}.json").read_text(encoding="utf-8")))
            for n in forest.MODEL_TARGETS}
        self.lstms = {n: train_lstm.load(MODELS / "lstm" / f"{n}.pt", "cpu")
                      for n in forest.MODEL_TARGETS}
        self.sarimax = {p.stem: json.loads(p.read_text(encoding="utf-8"))
                        for p in (MODELS / "sarimax").glob("*.json")}

    def inputs(self, weather, air, moment):
        """Features for T and the 47 hours before it (the LSTM sequence)."""
        times = pd.date_range(end=moment, periods=lstm.STEPS, freq="h")
        return (features.issue_features(weather, air, times),
                features.horizon_features(weather, pd.DatetimeIndex([moment])))

    def forest(self, name, issue, horizon):
        model, meta = self.forests[name]
        table = features.model_table(issue.iloc[[-1]], horizon)
        return forest.predict(name, model, table[meta["features"]].to_numpy("float32"))

    def lstm(self, name, issue, horizon):
        import torch

        net, meta = self.lstms[name]
        scaler = meta["scaler"]
        known = horizon[meta["horizon"][:-1]].to_numpy("float32")
        lead = (np.arange(1, 25) / lstm.HORIZONS).astype("float32")[:, None]
        x = lstm.scaled(issue[meta["sequence"]].to_numpy("float32"), scaler["sequence"])
        known = lstm.scaled(np.concatenate([known, lead], axis=1), scaler["horizon"])
        net.eval()
        with torch.no_grad():
            value = net(torch.from_numpy(x[None]), torch.from_numpy(known[None]))[0]
            if name == "rain_occurrence":
                value = torch.sigmoid(value)
            elif name == "precipitation_mm":
                value = torch.nn.functional.softplus(value)
        mean, std = scaler["target"]
        out = value.numpy().astype("float64") * std + mean
        low, high = lstm.BOUNDS.get(name, (None, None))
        return out if low is None and high is None else np.clip(out, low, high)

    def sarimax_forecast(self, name, horizon, moment):
        """Returns (forecast, hours from the newest history value to T)."""
        from src.forecasting import sarimax

        data = self.sarimax_data
        delay = baselines.DELAY_HOURS["temperature_c" if name.startswith("wind_") else name]
        published = moment - features.HOUR * delay
        last = min(published, data.reference[name].last_valid_index(),
                   data.history.dropna().index.max())
        times, y, x = data.series(name, last + features.HOUR)
        newest = len(times) - 1
        steps = ((pd.DatetimeIndex(horizon["target_time"]) - times[newest]) // features.HOUR)
        future = sarimax.exog(horizon, pd.DatetimeIndex(horizon["target_time"]), name)
        out = sarimax.forecast(self.sarimax[name], y, x, np.full(len(horizon), newest), future,
                               steps.to_numpy().astype(int))
        return sarimax.clip(name, out), int((moment - last) / features.HOUR)

    def all(self, weather, air, moment):
        issue, horizon = self.inputs(weather, air, moment)
        out, age = {}, {}
        for name in forest.MODEL_TARGETS:
            out["random_forest", name] = self.forest(name, issue, horizon)
            out["lstm", name] = self.lstm(name, issue, horizon)
        for name in self.sarimax:
            out["sarimax", name], age[name] = self.sarimax_forecast(name, horizon, moment)
        return out, age, issue, horizon


def inference(weather, air, live: bool, lat_lon=None) -> dict:
    """Timing on a stored 2025 hour, a check of the path, and optionally now."""
    from scripts import train_lstm

    final = Final()
    moment = pd.Timestamp("2025-08-15T00:00", tz="UTC")
    made, _, issue, horizon = final.all(weather, air, moment)
    # The one-hour inference path must equal the batch path used in training.
    arrays, stored_horizon = train_lstm.load_arrays()
    mask = (arrays.targets["issue_time"] == moment).to_numpy()
    for name in forest.MODEL_TARGETS:
        net, meta = final.lstms[name]
        batch = train_lstm.predict_rows(arrays, name, net, meta["scaler"], mask, "cpu")
        if not np.allclose(batch, made["lstm", name], rtol=1e-5, atol=1e-5):
            raise RuntimeError(f"lstm {name}: one-hour inference differs from batch")
    out = {"cost": {}, "path_check": "one-hour LSTM inference equals batch inference"}
    for family, names, call in (
            ("random_forest", forest.MODEL_TARGETS, lambda n: final.forest(n, issue, horizon)),
            ("lstm", forest.MODEL_TARGETS, lambda n: final.lstm(n, issue, horizon)),
            ("sarimax", tuple(final.sarimax),
             lambda n: final.sarimax_forecast(n, horizon, moment))):
        for name in names:
            times = []
            for _ in range(5):
                start = time.perf_counter()
                call(name)
                times.append(time.perf_counter() - start)
            suffix = {"random_forest": "joblib", "lstm": "pt", "sarimax": "json"}[family]
            out["cost"][f"{family}/{name}"] = {
                "ms": round(1000 * float(np.median(times)), 1),
                "kb": round((MODELS / family / f"{name}.{suffix}").stat().st_size / 1000, 1)}
    if live:
        from src.forecasting import live_inputs

        current = pd.Timestamp.now(tz="UTC").floor("h")
        now_weather, now_air = live_inputs.load_live(*lat_lon)
        made, age, issue, horizon = final.all(now_weather, now_air, current)
        out["live"] = {
            "issue_time": str(current),
            "forecasts": len(made),
            "not_finite": [f"{m}/{n}" for (m, n), v in made.items() if not np.isfinite(v).all()],
            "empty_issue_features": int(issue.iloc[-1].isna().sum()),
            "empty_horizon_values": int(horizon.isna().sum().sum()),
            "sarimax_history_age_hours": age}
        pd.DataFrame([{"model": m, "target": n, "horizon_h": h + 1, "value": float(v[h])}
                      for (m, n), v in made.items() for h in range(24)]).to_csv(
            OUT / "live_forecast.csv", index=False)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="fetch current Open-Meteo inputs")
    args = parser.parse_args(argv)

    from scripts import train_lstm
    from scripts.build_features import history_inputs

    OUT.mkdir(parents=True, exist_ok=True)
    arrays, horizon = train_lstm.load_arrays()
    targets = arrays.targets
    weather, air, era5, cams = history_inputs()
    reference = baselines.reference_table(era5, cams)
    issue = pd.read_parquet(LOCAL / "issue_features.parquet")

    # Consolidated scores; with_others asserted equal rows and baseline scores.
    table = train_lstm.with_others(
        pd.read_csv(DATA / "lstm" / "metrics.csv").query("model not in ('random_forest', 'sarimax')"))
    table.to_csv(OUT / "by_horizon.csv", index=False)
    if table.groupby(["metric", "fold", "horizon_h"])["n"].nunique().max() != 1:
        raise RuntimeError("models were scored on different rows")
    for name in ("temperature_c", "us_aqi"):
        for _, start, end in VALIDATION_FOLDS:
            mask = dataset.evaluation_mask(targets, name, start, end).to_numpy()
            forest.check_availability(targets[mask], horizon.loc[mask, "fc_lead_day"]
                                      .to_numpy().astype(int))
    hashes = {f: hashlib.sha256((LOCAL / f).read_bytes()).hexdigest()
              for f in train_lstm.INPUTS}
    for path in (MODELS / "lstm").glob("*.json"):
        if json.loads(path.read_text(encoding="utf-8"))["input_sha256"] != hashes:
            raise RuntimeError(f"{path.stem}: inputs changed since training")
    for path in (MODELS / "random_forest").glob("*.json"):
        if json.loads(path.read_text(encoding="utf-8"))["input_sha256"] != hashes:
            raise RuntimeError(f"{path.stem}: inputs changed since training")
    sample = pd.date_range("2025-01-03T05:00", "2025-12-28T05:00", freq="977h", tz="UTC")
    integrity = {"training_partitions": check_partitions(targets),
                 "lstm_scalers": check_scalers(arrays),
                 "feature_truncation_hours": check_features(weather, air, issue, sample),
                 "scored_rows_identical": True, "inputs_unchanged": True}
    print("integrity", integrity, flush=True)

    lat_lon = None
    if args.live:
        from src.config import load_settings

        settings = load_settings()
        lat_lon = (settings.city_lat, settings.city_lon)
    report = {"integrity": integrity, "rain": rainfall(targets, horizon, reference),
              "curves": curves(arrays), "stability": stability(table),
              "inference": inference(weather, air, args.live, lat_lon)}
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("written", OUT / "report.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
