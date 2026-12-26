"""Champion against challengers on labels neither has seen, and publication.

For each target the challenger is fitted at V_start and both models forecast the
same issue hours in [V_start, V_start + 7 days). V_start must be later than the
champion's own training cutoff, so no validation label was readable to either
model when it was fitted. The frozen 2026 results are never read.

The current champions are named by the newest version of the registry model
karachi_champion_manifest. It is written last, after the new bundle has been
downloaded and checked, so a failed run leaves the working champions in place.
Before the first promotion, the pinned version in docs/model_registry.json is
the champion.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from src.forecasting import dataset, features, forest, inference, registry
from src.training.data import Frames

MANIFEST_NAME = "karachi_champion_manifest"
MANIFEST_FILE = "champion_manifest.json"
WINDOW = pd.Timedelta(days=7)
MIN_ADVANCE = pd.Timedelta(days=1)  # new data the challenger must be able to use
MIN_COVERAGE = 0.9  # share of the window's (T, h) rows that must be scorable
MIN_IMPROVEMENT = 0.02  # relative fall in mean error
MIN_DAYS_BETTER = 4  # of the window's 7 issue days
MIN_WET_HOURS = 24
# target -> models it is made of. Each is promoted as a whole or not at all.
TARGETS = {
    "temperature_c": ("temperature_c",),
    "relative_humidity_pct": ("relative_humidity_pct",),
    "precipitation_mm": ("precipitation_mm",),
    "rain_occurrence": ("rain_occurrence",),
    "wind_speed_ms": ("wind_speed_ms",),
    "wind_direction_deg": ("wind_u_ms", "wind_v_ms"),
    "us_aqi": ("us_aqi",),
    "uv_index": ("uv_index",),
}
RAIN = ("precipitation_mm", "rain_occurrence")
# Families the production bundle can serve. SARIMAX is compared, never promoted.
PROMOTABLE = ("random_forest", "lstm")


class PromotionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Window:
    start: pd.Timestamp  # first issue time, and the challengers' cutoff
    end: pd.Timestamp  # exclusive, for issue times
    eligible: bool
    reason: str


def window(target: str, champion_cutoff, newest_label, now) -> Window:
    """The latest 7 issue days whose 24 horizons all have readable labels."""
    delay = dataset.LABEL_DELAY[target if target in dataset.LABEL_DELAY else "temperature_c"]
    newest = min(pd.Timestamp(newest_label), pd.Timestamp(now) - delay)
    end = (newest - features.HOUR * max(features.HORIZONS) + features.HOUR).floor("D")
    start = end - WINDOW
    needed = pd.Timestamp(champion_cutoff) + MIN_ADVANCE
    if start >= needed:
        return Window(start, end, True, "eligible")
    missing = needed.ceil("D") - start
    return Window(start, end, False,
                  f"insufficient unseen labels: window would start {start:%Y-%m-%d}, the "
                  f"champion was fitted {pd.Timestamp(champion_cutoff):%Y-%m-%d %H:%M}; "
                  f"about {missing.days} more days of labels are needed")


def errors(frames: Frames, target: str, predictions: dict[str, np.ndarray],
           mask: np.ndarray) -> np.ndarray:
    """Per-row error of one model on the masked rows; NaN where not scorable."""
    actual = frames.targets[f"target_{target}"].to_numpy("float64")
    if target == "wind_direction_deg":
        value = forest.direction_from(predictions["wind_u_ms"], predictions["wind_v_ms"])
        error = np.abs((value - actual + 180) % 360 - 180)
        calm = frames.targets["target_wind_speed_ms"].to_numpy("float64")
        error[~(calm >= inference.MIN_WIND_FOR_DIRECTION)] = np.nan
    elif target == "rain_occurrence":
        error = (predictions[target] - actual) ** 2  # Brier
    else:
        value = predictions[target]
        limits = inference.OUTPUTS.get(target if target != "precipitation_mm" else "rainfall_mm")
        if limits:
            value = np.clip(value, *limits[2])
        error = np.abs(value - actual)
    return np.where(mask, error, np.nan)


def decide(frames: Frames, target: str, champion: np.ndarray, challengers: dict,
           mask: np.ndarray) -> dict:
    """Score every model on the rows all of them have, and name a winner or none.

    `champion` and each entry of `challengers` are per-row errors.
    """
    keep = mask & np.isfinite(champion)
    for values in challengers.values():
        keep = keep & np.isfinite(values)
    wanted = int(mask.sum())
    report = {"rows": int(keep.sum()), "rows_in_window": wanted, "promote": None}
    if not wanted or keep.sum() < MIN_COVERAGE * wanted or not challengers:
        return {**report, "reason": "too few rows that every model can forecast"}
    day = frames.horizon.loc[keep, "issue_time"].dt.floor("D").to_numpy()
    base = float(champion[keep].mean())
    report["champion"] = base
    report["challengers"] = {}
    for family, values in challengers.items():
        better = pd.Series(champion[keep] - values[keep]).groupby(day).mean()
        report["challengers"][family] = {"error": float(values[keep].mean()),
                                         "days_better": int((better > 0).sum())}
    allowed = {f: s for f, s in report["challengers"].items() if f in PROMOTABLE}
    if not allowed:
        return {**report, "reason": "no promotable challenger"}
    best = min(allowed, key=lambda f: allowed[f]["error"])
    score = allowed[best]
    if not (score["error"] <= base * (1 - MIN_IMPROVEMENT) and base > 0):
        return {**report, "reason": "champion kept: no challenger improves enough"}
    if score["days_better"] < MIN_DAYS_BETTER:
        return {**report, "reason": "champion kept: improvement is not spread over the days"}
    if target in RAIN:
        # Rainfall stays experimental; it must also beat forecasting no rain.
        actual = frames.targets[f"target_{target}"].to_numpy("float64")[keep]
        hours = frames.targets.loc[keep, "target_time"][actual > 0].nunique()
        nothing = float(np.abs(actual).mean())
        if hours < MIN_WET_HOURS:
            return {**report, "reason": f"champion kept: only {hours} wet hours in the window"}
        if score["error"] >= nothing:
            return {**report, "reason": "champion kept: no better than forecasting no rain"}
    return {**report, "promote": best, "reason": f"{best} improves on the champion"}


def current(store, pins: dict, folder: Path) -> tuple[Path, int, dict]:
    """(verified champion bundle folder, manifest version, pin). 0 means bootstrap."""
    folder = Path(folder)
    versions = store.get_models(MANIFEST_NAME) or []
    if not versions:
        pin, number = pins[registry.CHAMPION_NAME], 0
    else:
        model = max(versions, key=lambda m: m.version)
        number = model.version
        model.download(local_path=str(folder / "manifest"))
        info = json.loads((folder / "manifest" / registry.INFO).read_text(encoding="utf-8"))
        registry.verify_files(folder / "manifest", info)
        if f"fingerprint={registry.fingerprint(info['files'])}" not in (model.description or ""):
            raise PromotionError("the champion manifest does not match its description")
        body = json.loads((folder / "manifest" / MANIFEST_FILE).read_text(encoding="utf-8"))
        pin = body["bundle"]
    bundle = registry.download(store, registry.CHAMPION_NAME, pin, folder / "bundle")
    return bundle, number, pin


def assemble(champion: Path, candidates: Path, replaced: dict[str, dict], version: str,
             record: dict, folder: Path) -> Path:
    """A new bundle: the champion's files with only the promoted models swapped."""
    champion, folder = Path(champion), Path(folder)
    manifest = json.loads((champion / "manifest.json").read_text(encoding="utf-8"))
    folder.mkdir(parents=True)
    for name, entry in manifest["models"].items():
        source = champion
        if name in replaced:
            entry, source = replaced[name], Path(candidates) / replaced[name]["family"]
            manifest["models"][name] = entry
        for key in ("file", "scaler_file"):
            if key in entry:
                shutil.copyfile(source / entry[key], folder / entry[key])
    manifest.update(version=version, promotion=record,
                    cutoff=str(max(pd.Timestamp(e["cutoff"]) for e in manifest["models"].values())),
                    holdout_evaluation="per promoted target, see promotion; others unchanged")
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return folder


def publish(store, bundle: Path, previous: int, work: Path, parity) -> dict:
    """Register the bundle, check the download, then move the manifest to it.

    `parity(folder)` must raise if the downloaded bundle does not reproduce the
    evaluated forecasts. Nothing earlier is changed or deleted.
    """
    work = Path(work)
    info = registry.package_champions(
        bundle, work / "package",
        evaluation="promoted targets beat the previous champion on unseen labels")
    version, _ = registry.register(store, registry.CHAMPION_NAME, work / "package")
    pin = {"version": version, "fingerprint": info["fingerprint"], "files": info["files"]}
    parity(registry.download(store, registry.CHAMPION_NAME, pin, work / "check"))
    newest = max((m.version for m in store.get_models(MANIFEST_NAME) or []), default=0)
    if newest != previous:
        raise PromotionError("another run moved the champion manifest; nothing published")
    promoted = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))["promotion"]
    body = work / MANIFEST_FILE
    body.write_text(json.dumps({"sequence": previous + 1, "bundle": pin,
                                "promotion": promoted}, indent=2), encoding="utf-8")
    registry._write(work / "manifest", [body],
                    {"kind": "champion manifest",
                     "training_cutoff": json.loads((bundle / "manifest.json")
                                                   .read_text(encoding="utf-8"))["cutoff"]})
    number, _ = registry.register(store, MANIFEST_NAME, work / "manifest")
    return {"bundle_version": version, "manifest_version": number}
