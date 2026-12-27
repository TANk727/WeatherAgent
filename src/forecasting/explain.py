"""SHAP explanations of the champion forecasts. Nothing is trained or changed.

Every explanation says how much each group of inputs moved one forecast away
from a base value, in the unit of the forecast: base + contributions = forecast.

- Random forests: exact tree SHAP per column, summed into groups. The base is
  the mean over the training rows the trees hold.
- LSTMs: SHAP values of the groups, estimated by permutation. A group that is
  "off" takes its values from background cases, so the base is their mean
  forecast. All 48 hours of an input are on or off together.

This describes what the model used, not what causes the weather. Inputs that
move together (temperature now and forecast) share credit arbitrarily.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from src.forecasting import features, forest, inference, lstm

BACKGROUND = Path(__file__).resolve().parent.parent.parent / "config" / "explain_background.npz"
PERMUTATIONS = 20
TOLERANCE = 1e-3  # allowed gap between base + contributions and the forecast
KINDS = (  # first match wins
    (r"missing|coverage|lead_day", "Data availability"),
    (r"^horizon", "Hours ahead"),
    (r"_hour_(sin|cos)$", "Hour of day"),
    (r"_doy_(sin|cos)$", "Time of year"),
)
SOURCES = {"fc": "GFS forecast", "wx": "Recent GFS", "aq24": "Recent CAMS"}
SUBJECTS = ((r"temperature", "temperature"), (r"humidity", "humidity"),
            (r"precipitation", "rain"), (r"wind", "wind"), (r"uv_index", "UV"),
            (r"us_aqi", "AQI"), (r"pm", "particles"), (r"_(o3|no2|so2|co)_", "gases"))


def group_of(column: str) -> str:
    for pattern, name in KINDS:
        if re.search(pattern, column):
            return name
    source, _, rest = column.partition("_")
    for pattern, name in SUBJECTS:
        if re.search(pattern, f"_{rest}"):
            return f"{SOURCES[source]}: {name}"
    raise ValueError(f"no group for {column}")


def _positions(columns: list[str]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for i, column in enumerate(columns):
        out.setdefault(group_of(column), []).append(i)
    return out


def _check(name: str, base, parts, forecast) -> None:
    gap = np.abs(base + parts.sum(axis=0) - forecast).max()
    if not gap <= TOLERANCE * max(1.0, np.abs(forecast).max()):
        raise RuntimeError(f"{name}: contributions miss the forecast by {gap:.4g}")


def explain_forest(name: str, model, columns: list[str], x: np.ndarray) -> dict:
    """x: (row, column). Contributions are (group, row)."""
    import shap

    # Without a background the trees' own training counts are used.
    found = shap.TreeExplainer(model)(x, check_additivity=False)
    values, base = found.values, np.asarray(found.base_values)
    if name in forest.CLASSIFIERS:  # probability of rain
        values, base = values[..., 1], base[..., 1]
    groups = _positions(columns)
    parts = np.stack([values[:, i].sum(axis=1) for i in groups.values()])
    base, forecast = base.reshape(-1), forest.predict(name, model, x)
    _check(name, base, parts, forecast)
    return {"groups": list(groups), "base": base, "parts": parts, "forecast": forecast}


def _lstm_values(name: str, net, meta: dict, sequence, known) -> np.ndarray:
    """(case, horizon) in physical units, before the limits; as Bundle._lstm."""
    import torch

    with torch.no_grad():
        value = net(torch.from_numpy(sequence), torch.from_numpy(known))
        if name == "precipitation_mm":
            value = torch.nn.functional.softplus(value)
        elif name == "rain_occurrence":
            value = torch.sigmoid(value)
    mean, std = meta["scaler"]["target"]
    return value.numpy().astype("float64") * std + mean


def _lstm_inputs(meta: dict, sequence: np.ndarray, known: np.ndarray):
    return (lstm.scaled(sequence, meta["scaler"]["sequence"]),
            lstm.scaled(known, meta["scaler"]["horizon"]))


def explain_lstm(name: str, net, meta: dict, sequence: np.ndarray, known: np.ndarray,
                 background: tuple, permutations: int = PERMUTATIONS) -> dict:
    """One case: sequence (48, input), known (24, input). Contributions are
    (group, horizon); each horizon is explained by its own forecast row."""
    import shap

    seq_at, known_at = _positions(meta["sequence"]), _positions(meta["horizon"])
    groups = list(dict.fromkeys([*known_at, *seq_at]))
    own_seq, own_known = _lstm_inputs(meta, sequence, known)
    back_seq, back_known = _lstm_inputs(meta, *background)
    size = len(back_seq)
    on_seq = np.zeros((len(groups), len(meta["sequence"])), bool)
    on_known = np.zeros((len(groups), len(meta["horizon"])), bool)
    for i, group in enumerate(groups):
        on_seq[i, seq_at.get(group, [])] = True
        on_known[i, known_at.get(group, [])] = True

    def value(switches: np.ndarray) -> np.ndarray:
        chosen = np.asarray(switches) > 0.5
        out = []
        for row in chosen:
            pick_seq, pick_known = on_seq[row].any(axis=0), on_known[row].any(axis=0)
            out.append((np.where(pick_seq, own_seq, back_seq),
                        np.where(pick_known, own_known, back_known)))
        values = _lstm_values(name, net, meta, np.concatenate([s for s, _ in out]),
                              np.concatenate([k for _, k in out]))
        return values.reshape(len(chosen), size, -1).mean(axis=1)

    count = len(groups)
    explainer = shap.PermutationExplainer(value, np.zeros((1, count)), seed=0)
    found = explainer(np.ones((1, count)), max_evals=permutations * (2 * count + 1), silent=True)
    parts, base = found.values[0], np.asarray(found.base_values).reshape(-1)
    forecast = _lstm_values(name, net, meta, own_seq[None], own_known[None])[0]
    _check(name, base, parts, forecast)
    return {"groups": groups, "base": base, "parts": parts, "forecast": forecast}


# -- one live forecast -------------------------------------------------------
def load_background(path: Path = BACKGROUND) -> tuple[np.ndarray, np.ndarray]:
    with np.load(path, allow_pickle=False) as found:
        if (tuple(found["sequence_columns"]) != lstm.SEQUENCE):
            raise ValueError("the background was built for other inputs")
        return found["sequence"], found["known"]


def horizon_array(horizon: pd.DataFrame, columns: list[str]) -> np.ndarray:
    lead = (horizon["horizon_h"].to_numpy() / lstm.HORIZONS).astype("float32")[:, None]
    return np.concatenate([horizon[columns[:-1]].to_numpy("float32"), lead], axis=1)


def explain(bundle, weather: pd.DataFrame, air: pd.DataFrame, issue_time, background: tuple,
            now=None, permutations: int = PERMUTATIONS) -> dict:
    """{model: groups, base, parts (group, 24), forecast}, for the same inputs
    and checks as `bundle.forecast`. A model with an unavailable value is left
    out. Wind direction has no model of its own: see its two components."""
    result = bundle.forecast(weather, air, issue_time, now=now)
    moment = pd.Timestamp(result["issue_time"])
    weather, _ = inference._within_limits(weather)
    air, _ = inference._within_limits(air)
    hours = pd.date_range(end=moment, periods=lstm.STEPS, freq="h")
    issue = features.issue_features(weather, air, hours)
    horizon = features.horizon_features(weather, pd.DatetimeIndex([moment]))
    table = features.model_table(issue.iloc[[-1]], horizon)
    out = {}
    for output, (needed, unit, _, _) in inference.OUTPUTS.items():
        if any(r["values"][output]["status"] == "unavailable" for r in result["forecasts"]):
            continue
        for name in needed:
            model, detail = bundle.models[name]
            if bundle.manifest["models"][name]["family"] == "random_forest":
                found = explain_forest(name, model, detail, table[detail].to_numpy("float32"))
            else:
                found = explain_lstm(
                    name, model, detail, issue[detail["sequence"]].to_numpy("float32"),
                    horizon_array(horizon, detail["horizon"]), background, permutations)
            out[name] = {**found, "unit": "m/s" if len(needed) > 1 else unit}
    return {"issue_time": result["issue_time"], "bundle": bundle.manifest["version"],
            "models": out}
