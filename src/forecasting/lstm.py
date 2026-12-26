"""One-layer LSTM over the 48 hours to the issue time, 24 horizons at once.

The sequence is the hourly lag_0h columns of the issue features: what was
readable at each hour (day-1 GFS forecast for that hour, CAMS from 24 h before).
Windows are cut per batch from one hourly array, so overlapping sequences are
never stored. Each horizon's known forecast features join the encoder state in a
shared head.

A missing input is set to zero after scaling (the training mean); the two
sequence flags and fc_missing tell the model. A missing label is left out of the
loss. torch is imported only when a model is built.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.forecasting import dataset, features

STEPS = 48
HORIZONS = len(features.HORIZONS)
SEQUENCE = (
    *(f"wx_{n}_lag_0h" for n in ("temperature_c", "relative_humidity_pct", "precipitation_mm",
                                 "wind_speed_ms", "wind_u_ms", "wind_v_ms")),
    *(f"aq24_{n}_lag_0h" for n in features.AIR_VARS.values()),
    "issue_hour_sin", "issue_hour_cos", "issue_doy_sin", "issue_doy_cos",
    "wx_missing_lag_0h", "aq24_missing_lag_0h",
)
CONFIG = {"steps": STEPS, "hidden": 32, "layers": 1, "batch_size": 64, "learning_rate": 0.001,
          "max_epochs": 15, "patience": 3, "inner_validation_days": 90, "seed": 42}
BOUNDS = {"relative_humidity_pct": (0, 100), "precipitation_mm": (0, None),
          "wind_speed_ms": (0, None), "us_aqi": (0, None), "uv_index": (0, None)}


class Arrays:
    """Hourly sequence rows, and horizon rows as (issue, horizon, feature)."""

    def __init__(self, issue: pd.DataFrame, horizon: pd.DataFrame, targets: pd.DataFrame):
        times = issue.index
        if not (np.diff(times.asi8) == np.diff(times.asi8)[0]).all() or (
                times[1] - times[0]) != features.HOUR:
            raise ValueError("issue times must be consecutive hours")
        expected = times.repeat(HORIZONS)
        steps = np.tile(np.arange(1, HORIZONS + 1), len(times))
        for table in (horizon, targets):
            if not (pd.DatetimeIndex(table["issue_time"]).equals(expected)
                    and (table["horizon_h"].to_numpy() == steps).all()):
                raise ValueError("rows must be ordered by issue time and horizon")
        self.times, self.targets = times, targets
        self.sequence = issue[list(SEQUENCE)].to_numpy("float32")
        self.columns = [c for c in horizon.columns
                        if c not in ("issue_time", "target_time", "horizon_h")]
        known = horizon[self.columns].to_numpy("float32")
        lead = (steps / HORIZONS).astype("float32")[:, None]
        self.horizon = np.concatenate([known, lead], axis=1).reshape(len(times), HORIZONS, -1)

    def labels(self, name: str) -> np.ndarray:
        return self.targets[f"target_{name}"].to_numpy("float32").reshape(-1, HORIZONS)

    def training(self, name: str, cutoff) -> np.ndarray:
        """The forests' eligibility rule, as (issue, horizon)."""
        return dataset.training_mask(self.targets, name, cutoff).to_numpy().reshape(-1, HORIZONS)

    def issues(self, mask: np.ndarray) -> np.ndarray:
        """Issue positions with a usable row and a full sequence."""
        found = np.flatnonzero(mask.any(axis=1))
        return found[found >= STEPS - 1]


def windows(sequence: np.ndarray, issues: np.ndarray) -> np.ndarray:
    """(batch, STEPS, feature) ending at each issue position."""
    if issues.min() < STEPS - 1:
        raise ValueError("not enough history for a sequence")
    return sequence[issues[:, None] + np.arange(1 - STEPS, 1)]


def _moments(values: np.ndarray) -> tuple[list, list]:
    present = ~np.isnan(values)
    count = np.maximum(present.sum(axis=0), 1)
    mean = np.where(present, values, 0).sum(axis=0, dtype="float64") / count
    std = np.sqrt((np.where(present, values - mean, 0) ** 2).sum(axis=0) / count)
    return mean.tolist(), np.where(std > 1e-6, std, 1.0).tolist()


def fit_scaler(arrays: Arrays, name: str, mask: np.ndarray) -> dict:
    """Means and scales from training rows only."""
    issues = arrays.issues(mask)
    labels = arrays.labels(name)[mask]
    mean, std = float(labels.mean()), float(labels.std()) or 1.0
    if name == "rain_occurrence":
        mean, std = 0.0, 1.0
    elif name == "precipitation_mm":
        mean = 0.0  # keeps softplus output a nonnegative amount
    first = arrays.issues(mask)[0] - (STEPS - 1)
    return {"sequence": _moments(arrays.sequence[first:issues[-1] + 1]),
            "horizon": _moments(arrays.horizon[mask]), "target": (mean, std)}


def scaled(values: np.ndarray, moments) -> np.ndarray:
    mean, std = (np.asarray(m, "float32") for m in moments)
    return np.nan_to_num((values - mean) / std, nan=0.0)


def build(horizon_width: int, hidden: int = CONFIG["hidden"]):
    import torch
    from torch import nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.encoder = nn.LSTM(len(SEQUENCE), hidden, num_layers=1, batch_first=True)
            self.head = nn.Sequential(nn.Linear(hidden + horizon_width, hidden), nn.ReLU(),
                                      nn.Linear(hidden, 1))

        def forward(self, sequence, horizon):
            _, (state, _) = self.encoder(sequence)
            state = state[-1][:, None, :].expand(-1, horizon.shape[1], -1)
            return self.head(torch.cat([state, horizon], dim=2)).squeeze(2)

    return Net()


def device_for(name: str = "auto") -> str:
    import torch

    if name == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    return name


def _inputs(arrays: Arrays, scaler: dict):
    return (scaled(arrays.sequence, scaler["sequence"]),
            scaled(arrays.horizon, scaler["horizon"]))


def _loss(name: str, output, label, weight):
    from torch.nn import functional as F

    if name == "rain_occurrence":
        each = F.binary_cross_entropy_with_logits(output, label, reduction="none")
    else:
        if name == "precipitation_mm":
            output = F.softplus(output)
        each = (output - label) ** 2
    return (each * weight).sum()


def fit(arrays: Arrays, name: str, scaler: dict, mask: np.ndarray, epochs: int,
        validation: np.ndarray | None = None, device: str = "cpu", config: dict = CONFIG):
    """Train for `epochs`, or stop early on the `validation` rows.

    Returns (net with the best weights, history). history["best_epoch"] is the
    number of epochs to use when refitting on more data.
    """
    import torch

    torch.manual_seed(config["seed"])
    order = np.random.default_rng(config["seed"])
    sequence, horizon = _inputs(arrays, scaler)
    mean, std = scaler["target"]
    labels = arrays.labels(name)

    def batches(rows, issues):
        for start in range(0, len(issues), config["batch_size"]):
            chosen = issues[start:start + config["batch_size"]]
            weight = rows[chosen]
            label = np.where(weight, (labels[chosen] - mean) / std, 0).astype("float32")
            yield tuple(torch.from_numpy(a).to(device) for a in (
                windows(sequence, chosen), horizon[chosen], label,
                weight.astype("float32")))

    net = build(horizon.shape[2], config["hidden"]).to(device)
    optimiser = torch.optim.Adam(net.parameters(), lr=config["learning_rate"])
    train_issues = arrays.issues(mask)
    best, best_loss, best_epoch, history = None, np.inf, 0, []
    for epoch in range(1, epochs + 1):
        net.train()
        total = count = 0.0
        for x, known, label, weight in batches(mask, order.permutation(train_issues)):
            optimiser.zero_grad()
            loss = _loss(name, net(x, known), label, weight)
            (loss / weight.sum()).backward()
            optimiser.step()
            total, count = total + loss.item(), count + weight.sum().item()
        entry = {"epoch": epoch, "train_loss": total / count}
        if validation is not None:
            net.eval()
            with torch.no_grad():
                parts = [(_loss(name, net(x, known), label, weight).item(), weight.sum().item())
                         for x, known, label, weight in
                         batches(validation, arrays.issues(validation))]
            entry["validation_loss"] = sum(p[0] for p in parts) / sum(p[1] for p in parts)
        history.append(entry)
        current = entry.get("validation_loss", -epoch)  # no validation: keep the last
        if not np.isfinite(entry["train_loss"]):
            raise RuntimeError(f"{name}: training loss is not finite")
        if current < best_loss:
            best_loss, best_epoch = current, epoch
            best = {k: v.detach().clone() for k, v in net.state_dict().items()}
        elif epoch - best_epoch >= config["patience"]:
            break
    net.load_state_dict(best)
    return net, {"best_epoch": best_epoch, "epochs_run": len(history), "history": history}


def predict(net, arrays: Arrays, name: str, scaler: dict, issues: np.ndarray,
            device: str = "cpu") -> np.ndarray:
    """(issue, horizon) in physical units; for rain the probability of a wet hour."""
    import torch

    sequence, horizon = _inputs(arrays, scaler)
    mean, std = scaler["target"]
    out = []
    net.eval()
    with torch.no_grad():
        for start in range(0, len(issues), 512):
            chosen = issues[start:start + 512]
            value = net(torch.from_numpy(windows(sequence, chosen)).to(device),
                        torch.from_numpy(horizon[chosen]).to(device))
            if name == "rain_occurrence":
                value = torch.sigmoid(value)
            elif name == "precipitation_mm":
                value = torch.nn.functional.softplus(value)
            out.append(value.cpu().numpy())
    out = np.concatenate(out).astype("float64") * std + mean
    low, high = BOUNDS.get(name, (None, None))
    return out if low is None and high is None else np.clip(out, low, high)
