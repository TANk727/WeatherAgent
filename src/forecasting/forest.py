"""Random Forests: one horizon-aware model per target, on CPU.

Missing values are left as NaN, which scikit-learn's trees split on directly,
so there is no imputation or scaling to fit. scikit-learn is imported only when
a model is fitted or loaded.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from src.data.splits import GFS_PUBLICATION_DELAY_HOURS
from src.forecasting import baselines, features

# Wind direction is learned as u and v.
MODEL_TARGETS = ("temperature_c", "relative_humidity_pct", "precipitation_mm",
                 "rain_occurrence", "wind_speed_ms", "wind_u_ms", "wind_v_ms",
                 "us_aqi", "uv_index")
CLASSIFIERS = ("rain_occurrence",)
PARAMS = {"n_estimators": 50, "max_depth": 12, "min_samples_leaf": 5,
          "n_jobs": 2, "random_state": 42}
# Raw forecast column that is itself a baseline for the target.
FORECAST = {
    "temperature_c": "fc_temperature_c",
    "relative_humidity_pct": "fc_relative_humidity_pct",
    "precipitation_mm": "fc_precipitation_mm",
    "wind_speed_ms": "fc_wind_speed_ms",
}


def fit(name: str, x: np.ndarray, y: np.ndarray, max_samples=None, params=PARAMS):
    from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor

    kind = RandomForestClassifier if name in CLASSIFIERS else RandomForestRegressor
    if np.isnan(y).any():
        raise ValueError("training labels must not be missing")
    return kind(**params, max_samples=max_samples).fit(x, y)


def predict(name: str, model, x: np.ndarray) -> np.ndarray:
    """The value, or for rain the probability of a wet hour.

    One thread: with more, trees are summed in the order they finish, which
    changes the last digits from run to run.
    """
    model.n_jobs = 1
    if name not in CLASSIFIERS:
        return model.predict(x)
    wet = list(model.classes_).index(1) if 1 in model.classes_ else None
    return model.predict_proba(x)[:, wet] if wet is not None else np.zeros(len(x))


def direction_from(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Degrees the wind comes from."""
    return np.rad2deg(np.arctan2(-u, -v)) % 360


def check_availability(rows: pd.DataFrame, lead_day: np.ndarray) -> None:
    """Raise unless both operational baselines were readable at each issue time.

    `rows` has issue_time and target_time.
    """
    issue = pd.DatetimeIndex(rows["issue_time"])
    target = pd.DatetimeIndex(rows["target_time"])
    if not ((lead_day >= 1) & (lead_day <= 2)).all():
        raise ValueError("forecast lead must be previous_day1 or 2")
    run = (target - pd.to_timedelta(24 * lead_day, unit="h")).floor("6h")
    if not (run + features.HOUR * GFS_PUBLICATION_DELAY_HOURS <= issue).all():
        raise ValueError("a GFS forecast was not published at issue time")
    for name in ("temperature_c", "us_aqi"):
        newest = issue - features.HOUR * baselines.DELAY_HOURS[name]
        if not baselines.published_by(newest, issue, name):
            raise ValueError("a persistence value was not published at issue time")


def reference_predictions(name: str, rows: pd.DataFrame, reference: pd.DataFrame,
                          forecast: pd.DataFrame) -> dict[str, np.ndarray]:
    """Baseline predictions for the same (T, h) rows.

    `name` is a column of the reference table, or wind_direction_deg.
    `forecast` holds the horizon feature rows aligned with `rows`.
    """
    issue = pd.DatetimeIndex(rows["issue_time"])
    target = pd.DatetimeIndex(rows["target_time"])
    delay = baselines.DELAY_HOURS.get(name, baselines.DELAY_HOURS["temperature_c"])

    def at(moment):
        return reference[name].reindex(moment).to_numpy(dtype="float64")

    out = {"seasonal_naive": at(target - features.HOUR * baselines.SEASONAL_HOURS),
           "persistence": at(issue - features.HOUR * delay)}
    if name in FORECAST:
        out["gfs_forecast"] = forecast[FORECAST[name]].to_numpy(dtype="float64")
    elif name == "wind_direction_deg":
        out["gfs_forecast"] = direction_from(
            forecast["fc_wind_u_ms"].to_numpy("float64"),
            forecast["fc_wind_v_ms"].to_numpy("float64"))
    return out


def common_rows(predictions: dict[str, np.ndarray], actual: np.ndarray) -> np.ndarray:
    """Rows every predictor and the label have, so that scores are comparable."""
    keep = ~np.isnan(actual)
    for values in predictions.values():
        keep &= ~np.isnan(values)
    return keep


def rain_scores(probability: np.ndarray, actual: np.ndarray) -> dict:
    """`actual` is 0/1. Yes means probability 0.5 or more; Brier uses the probability."""
    said, wet = probability >= 0.5, actual >= 0.5
    hits, n_said, n_wet = int((said & wet).sum()), int(said.sum()), int(wet.sum())
    return {"n": len(actual),
            "precision": hits / n_said if n_said else np.nan,
            "recall": hits / n_wet if n_wet else np.nan,
            "f1": 2 * hits / (n_said + n_wet) if n_said + n_wet else np.nan,
            "brier": float(((probability - wet) ** 2).mean()), "wet_hours": n_wet}


def save(model, path: Path) -> None:
    import joblib

    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, path, compress=3)


def load(path: Path):
    """Only for files this project wrote: joblib files can run code when loaded."""
    import joblib

    return joblib.load(path)


