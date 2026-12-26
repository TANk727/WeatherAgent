"""Train and apply models with the frozen configurations. Nothing is searched.

Every fit uses only labels readable at its cutoff (`dataset.training_mask`).
Predictions are arrays aligned with all (T, h) rows, NaN outside `mask`.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.data.splits import EMBARGO_HOURS, TRAIN_START
from src.forecasting import baselines, dataset, features, forest, inference, lstm, sarimax
from src.training.data import Frames

MAX_EMPTY = inference.MAX_EMPTY_FEATURES


def matrix(frames: Frames, columns: list[str], mask: np.ndarray) -> np.ndarray:
    """float32 forest input for the masked (T, h) rows."""
    rows = frames.horizon[mask]
    position = frames.issue.index.get_indexer(pd.DatetimeIndex(rows["issue_time"]))
    out = np.empty((len(rows), len(columns)), dtype="float32")
    for i, name in enumerate(columns):
        out[:, i] = (frames.issue[name].to_numpy()[position] if name in frames.issue
                     else rows[name].to_numpy())
    return out


def training_rows(frames: Frames, name: str, cutoff: pd.Timestamp) -> np.ndarray:
    """Eligible rows that also have their forecast inputs."""
    mask = dataset.training_mask(frames.targets, name, cutoff).to_numpy()
    mask = mask & (frames.horizon["fc_missing"].to_numpy() == 0)
    if not mask.any():
        raise ValueError(f"{name}: no training rows before {cutoff}")
    return mask


def _entry(frames: Frames, name: str, family: str, cutoff, mask: np.ndarray) -> dict:
    last = frames.targets.loc[mask, "target_time"].max()
    if last + dataset.LABEL_DELAY[name] > cutoff:
        raise RuntimeError(f"{name}: a label was not readable at the cutoff")
    return {"family": family, "cutoff": str(cutoff), "training_rows": int(mask.sum()),
            "first_label": str(frames.targets.loc[mask, "target_time"].min()),
            "last_label": str(last)}


def arrays(frames: Frames) -> lstm.Arrays:
    return lstm.Arrays(frames.issue[list(lstm.SEQUENCE)], frames.horizon, frames.targets)


def train_forest(frames: Frames, name: str, cutoff, columns: list[str], folder: Path) -> dict:
    mask = training_rows(frames, name, cutoff)
    y = frames.targets.loc[mask, f"target_{name}"].to_numpy("float32")
    samples = min(inference.FOREST_MAX_SAMPLES, len(y))
    model = forest.fit(name, matrix(frames, columns, mask), y, samples)
    path = folder / f"{name}.joblib"
    forest.save(model, path)
    return {**_entry(frames, name, "random_forest", cutoff, mask), "features": columns,
            "params": forest.PARAMS, "max_samples": samples, "file": path.name,
            "sha256": inference.digest(path), "bytes": path.stat().st_size}


def train_lstm(frames: Frames, data: lstm.Arrays, name: str, cutoff, epochs: int,
               folder: Path) -> dict:
    import torch

    mask = training_rows(frames, name, cutoff)
    shaped = mask.reshape(-1, lstm.HORIZONS)
    scaler = lstm.fit_scaler(data, name, shaped)
    net, _ = lstm.fit(data, name, scaler, shaped, epochs)
    meta = {"target": name, "scaler": scaler, "config": lstm.CONFIG, "epochs": epochs,
            "sequence": list(lstm.SEQUENCE), "horizon": [*data.columns, "horizon_fraction"]}
    path = folder / f"{name}.pt"
    folder.mkdir(parents=True, exist_ok=True)
    torch.save(net.state_dict(), path)
    path.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    return {**_entry(frames, name, "lstm", cutoff, mask), "epochs": epochs, "file": path.name,
            "sha256": inference.digest(path), "bytes": path.stat().st_size,
            "scaler_file": path.with_suffix(".json").name,
            "scaler_sha256": inference.digest(path.with_suffix(".json"))}


def load_model(folder: Path, name: str, entry: dict):
    """A model this run or a verified bundle wrote, checked against its hash."""
    path = folder / entry["file"]
    if inference.digest(path) != entry["sha256"]:
        raise ValueError(f"{entry['file']} does not match its hash")
    if entry["family"] == "random_forest":
        return forest.load(path), entry["features"]
    import torch

    meta = json.loads((folder / entry["scaler_file"]).read_text(encoding="utf-8"))
    net = lstm.build(len(meta["scaler"]["horizon"][0]), meta["config"]["hidden"])
    net.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    net.eval()
    return net, meta


def predict(frames: Frames, data: lstm.Arrays, name: str, family: str, model,
            mask: np.ndarray) -> np.ndarray:
    """A saved forest or LSTM on the masked rows, from a file or a bundle."""
    out = np.full(len(frames.horizon), np.nan)
    if not mask.any():
        return out
    if family == "random_forest":
        estimator, columns = model
        x = matrix(frames, columns, mask)
        values = forest.predict(name, estimator, x).astype("float64")
        out[mask] = np.where(np.isnan(x).mean(axis=1) <= MAX_EMPTY, values, np.nan)
        return out
    net, meta = model
    if meta["horizon"][:-1] != data.columns or meta["sequence"] != list(lstm.SEQUENCE):
        raise ValueError(f"{name}: the model expects other input columns")
    shaped = mask.reshape(-1, lstm.HORIZONS)
    issues = data.issues(shaped)
    values = np.full(shaped.shape, np.nan)
    values[issues] = lstm.predict(net, data, name, meta["scaler"], issues)
    out[mask] = values.reshape(-1)[mask]
    return out


def _series(frames: Frames, name: str, end):
    times = pd.date_range(TRAIN_START, end - features.HOUR, freq="h")
    return (times, frames.reference[name].reindex(times).to_numpy("float64"),
            sarimax.exog(frames.history_exog.reindex(times), times, name))


def _delay(name: str) -> int:
    return baselines.DELAY_HOURS["temperature_c" if name.startswith("wind_") else name]


def train_sarimax(frames: Frames, name: str, cutoff, config: dict, maxiter: int = 200) -> dict:
    """Frozen order, started from the frozen parameters of an earlier cutoff."""
    delay = features.HOUR * _delay(name)
    last = min(cutoff - features.HOUR * (EMBARGO_HOURS + 1), cutoff - delay)
    _, y, x = _series(frames, name, last + features.HOUR)
    earlier = pd.Timestamp(config["cutoff"]) < cutoff
    meta = sarimax.fit(y, x, config["order"], config["seasonal_order"], maxiter,
                       start_params=config["params"] if earlier else None)
    meta.update(target=name, cutoff=str(cutoff), observations=int((~np.isnan(y)).sum()))
    return meta


def predict_sarimax(frames: Frames, name: str, meta: dict, mask: np.ndarray) -> np.ndarray:
    out = np.full(len(frames.horizon), np.nan)
    if not mask.any():
        return out
    rows = frames.horizon[mask]
    end = rows["issue_time"].max() + features.HOUR
    times, y, x = _series(frames, name, end)
    delay = _delay(name)
    position = times.get_indexer(pd.DatetimeIndex(rows["issue_time"]))
    if (position < 0).any():
        raise ValueError("issue time outside the series")
    future = sarimax.exog(rows, pd.DatetimeIndex(rows["target_time"]), name)
    values = sarimax.forecast(meta, y, x, position - delay, future,
                              delay + rows["horizon_h"].to_numpy().astype(int))
    out[mask] = sarimax.clip(name, values)
    return out
