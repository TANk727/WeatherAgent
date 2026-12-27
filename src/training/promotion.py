"""Champion against challengers on labels neither has seen, and publication.

For each target the challenger is fitted at V_start and both models forecast the
same issue hours in [V_start, V_start + window_days). V_start must be later than
the champion's own training cutoff and than the rule's adoption, so no validation label was readable to either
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

RULE_FILE = Path(__file__).resolve().parents[2] / "config" / "promotion_rule.json"
MANIFEST_NAME = "karachi_champion_manifest"
MANIFEST_FILE = "champion_manifest.json"
MIN_ADVANCE = pd.Timedelta(days=1)  # new data the challenger must be able to use
MIN_COVERAGE = 0.9  # share of the window's (T, h) rows that must be scorable
MIN_WET_HOURS = 24
# The history refresh is scheduled at 03:43 UTC; GitHub often starts it late.
REFRESH_UTC = pd.Timedelta(hours=3, minutes=43)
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
class Rule:
    """Window length and thresholds, fixed before anything is scored."""

    window_days: int
    min_days_better: int
    min_improvement: float  # relative fall in mean error
    adopted_at: pd.Timestamp

    def __post_init__(self):
        if not (1 <= self.min_days_better <= self.window_days and 0 < self.min_improvement < 1):
            raise PromotionError("the promotion rule is not usable")

    @property
    def window(self) -> pd.Timedelta:
        return pd.Timedelta(days=self.window_days)


def load_rule(path: Path = RULE_FILE) -> Rule:
    saved = json.loads(Path(path).read_text(encoding="utf-8"))
    return Rule(saved["window_days"], saved["min_days_better"], saved["min_improvement"],
                pd.Timestamp(saved["adopted_at"]))


RULE = load_rule()


@dataclass(frozen=True)
class Window:
    start: pd.Timestamp  # first issue time, and the challengers' cutoff
    end: pd.Timestamp  # exclusive, for issue times
    eligible: bool
    reason: str


def window(target: str, champion_cutoff, newest_label, now, rule: Rule = RULE) -> Window:
    """The latest issue days of the window whose 24 horizons all have readable labels."""
    delay = dataset.LABEL_DELAY[target if target in dataset.LABEL_DELAY else "temperature_c"]
    newest = min(pd.Timestamp(newest_label), pd.Timestamp(now) - delay)
    end = (newest - features.HOUR * max(features.HORIZONS) + features.HOUR).floor("D")
    start = end - rule.window
    needed = max(pd.Timestamp(champion_cutoff) + MIN_ADVANCE, rule.adopted_at)
    if start >= needed:
        return Window(start, end, True, "eligible")
    missing = needed.ceil("D") - start
    return Window(start, end, False,
                  f"insufficient unseen labels: window would start {start:%Y-%m-%d}, the "
                  f"champion was fitted {pd.Timestamp(champion_cutoff):%Y-%m-%d %H:%M}; "
                  f"about {missing.days} more days of labels are needed")


def _served(target: str, predictions: dict[str, np.ndarray]) -> np.ndarray:
    """The value a user would see: direction from u and v, limits applied."""
    if target == "wind_direction_deg":
        return forest.direction_from(predictions["wind_u_ms"], predictions["wind_v_ms"])
    limits = inference.OUTPUTS.get({"precipitation_mm": "rainfall_mm"}.get(target, target))
    return np.clip(predictions[target], *limits[2]) if limits else predictions[target]


def _residual(frames: Frames, target: str, value: np.ndarray) -> np.ndarray:
    """value - actual per row; the signed angle, without calm hours, for direction."""
    gap = value - frames.targets[f"target_{target}"].to_numpy("float64")
    if target == "wind_direction_deg":
        gap = (gap + 180) % 360 - 180
        speed = frames.targets["target_wind_speed_ms"].to_numpy("float64")
        gap = np.where(speed >= inference.MIN_WIND_FOR_DIRECTION, gap, np.nan)
    return gap


def errors(frames: Frames, target: str, predictions: dict[str, np.ndarray],
           mask: np.ndarray) -> np.ndarray:
    """Per-row error of one model on the masked rows; NaN where not scorable."""
    gap = _residual(frames, target, _served(target, predictions))
    error = gap ** 2 if target == "rain_occurrence" else np.abs(gap)  # Brier for rain
    return np.where(mask, error, np.nan)


def day_before(frames: Frames, target: str) -> np.ndarray:
    """The project brief's naive baseline: the value 24 hours before each target
    hour. ERA5 publishes days late, so this is a yardstick, not a usable forecast."""
    column = "precipitation_mm" if target == "rain_occurrence" else target
    before = pd.DatetimeIndex(frames.horizon["target_time"]) - pd.Timedelta(days=1)
    value = frames.reference[column].reindex(before).to_numpy("float64")
    if target == "rain_occurrence":
        value = np.where(np.isnan(value), np.nan, value >= dataset.WET_MM)
    return value


def scores(frames: Frames, target: str, made: dict[str, dict], mask: np.ndarray) -> dict:
    """MAE, RMSE and R2 per model and for the naive baseline, on shared rows.

    Report only: it needs no champion, so it works before a comparison is
    allowed. Each model must have been fitted before the masked rows.
    """
    gaps = {name: _residual(frames, target, _served(target, p)) for name, p in made.items()}
    gaps["naive_24h"] = _residual(frames, target, day_before(frames, target))
    keep = mask.copy()
    for gap in gaps.values():
        keep &= np.isfinite(gap)
    out = {"rows": int(keep.sum()), "models": {}}
    if not out["rows"]:
        return out
    actual = frames.targets.loc[keep, f"target_{target}"].to_numpy("float64")
    spread = float(((actual - actual.mean()) ** 2).sum())
    for name, gap in gaps.items():
        squared = float((gap[keep] ** 2).sum())
        # R2 has no meaning for an angle, nor when every value is the same.
        r2 = None if target == "wind_direction_deg" or not spread else 1 - squared / spread
        out["models"][name] = {
            "mae": round(float(np.abs(gap[keep]).mean()), 4),
            "rmse": round((squared / out["rows"]) ** 0.5, 4),
            "r2": None if r2 is None else round(r2, 4)}
    return out


def first_eligible(target: str, champion_cutoff, rule: Rule = RULE) -> dict:
    """When a comparison can first happen, for one target.

    `labels_readable` applies the label delay the training code filters on.
    `first_refresh` is the earliest daily history refresh that has also stored
    them: it downloads CAMS to two days before its date, and ERA5 as far as the
    provider has published, observed to be six days before.
    """
    label = TARGETS[target][0]
    air = label in dataset.AIR_TARGETS
    delay = dataset.LABEL_DELAY[label]
    start = max(pd.Timestamp(champion_cutoff) + MIN_ADVANCE, rule.adopted_at).ceil("D")
    newest = start + rule.window - features.HOUR + features.HOUR * max(features.HORIZONS)
    readable = newest + delay
    stored = newest.floor("D") + pd.Timedelta(days=2 if air else 6)
    at = REFRESH_UTC + max(stored, (readable - REFRESH_UTC).ceil("D"))
    return {"window_start": start, "window_end": start + rule.window, "newest_label": newest,
            "labels_readable": readable, "first_refresh": at}


def decide(frames: Frames, target: str, champion: np.ndarray, challengers: dict,
           mask: np.ndarray, rule: Rule = RULE) -> dict:
    """Score every model on the rows all of them have, and name a winner or none.

    `champion` and each entry of `challengers` are per-row errors.
    """
    if target == "wind_direction_deg":  # calm hours are never scored, so not expected
        speed = frames.targets["target_wind_speed_ms"].to_numpy("float64")
        mask = mask & (speed >= inference.MIN_WIND_FOR_DIRECTION)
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
    if not (score["error"] <= base * (1 - rule.min_improvement) and base > 0):
        return {**report, "reason": "champion kept: no challenger improves enough"}
    if score["days_better"] < rule.min_days_better:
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


def champion_pin(store, pins: dict, folder: Path) -> tuple[int, dict]:
    """(manifest version, pin of the champion bundle). 0 means not yet promoted."""
    folder = Path(folder)
    versions = store.get_models(MANIFEST_NAME) or []
    if not versions:
        return 0, pins[registry.CHAMPION_NAME]
    model = max(versions, key=lambda m: m.version)
    model.download(local_path=str(folder / "manifest"))
    info = json.loads((folder / "manifest" / registry.INFO).read_text(encoding="utf-8"))
    registry.verify_files(folder / "manifest", info)
    if f"fingerprint={registry.fingerprint(info['files'])}" not in (model.description or ""):
        raise PromotionError("the champion manifest does not match its description")
    body = json.loads((folder / "manifest" / MANIFEST_FILE).read_text(encoding="utf-8"))
    return model.version, body["bundle"]


def current(store, pins: dict, folder: Path) -> tuple[Path, int, dict]:
    """(verified champion bundle folder, manifest version, pin)."""
    number, pin = champion_pin(store, pins, folder)
    bundle = registry.download(store, registry.CHAMPION_NAME, pin, Path(folder) / "bundle")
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
