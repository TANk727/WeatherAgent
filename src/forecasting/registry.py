"""Hopsworks Model Registry: package, register once, download and load.

    champions    the nine-model production bundle (inference.Bundle)
    challengers  the eight frozen SARIMAX models, never part of the bundle

A version is identified by a fingerprint of its model files, kept in the
registry description: registering unchanged files again does nothing.

Downloaded files are checked against hashes pinned in docs/model_registry.json
before anything is opened, because joblib files can run code. Hashes that come
with a download prove nothing about it.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
from importlib import metadata
from pathlib import Path

from src.data.splits import EMBARGO_HOURS, TRAIN_START
from src.forecasting import baselines, inference, sarimax

CHAMPION_NAME = "karachi_weather_champions"
SARIMAX_NAME = "karachi_sarimax_challengers"
INFO = "registry.json"
SARIMAX_TARGETS = tuple(sarimax.EXOG)
# Change when the meaning of the packaged metadata changes.
PACKAGE_FORMAT = 1


class RegistryError(RuntimeError):
    pass


def digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint(files: dict[str, str]) -> str:
    text = json.dumps([PACKAGE_FORMAT, sorted(files.items())])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _versions(*packages: str) -> dict[str, str]:
    return {"python": platform.python_version(),
            **{name: metadata.version(name) for name in packages}}


def _write(folder: Path, sources: list[Path], info: dict) -> dict:
    """Copy the files into an empty folder and add registry.json."""
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise RegistryError("the packaging folder is not empty")
    for source in sources:
        shutil.copyfile(source, folder / source.name)
    files = {source.name: digest(folder / source.name) for source in sources}
    info = {**info, "files": files, "fingerprint": fingerprint(files)}
    (folder / INFO).write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


def package_champions(bundle: Path, folder: Path, code_commit: str = "unknown",
                      evaluation: str | None = None) -> dict:
    """The bundle's own files, unchanged, plus a description of how to use them."""
    bundle = Path(bundle)
    inference.Bundle.load(bundle)  # every file must match the bundle manifest
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    names, targets = ["manifest.json"], {}
    for target, entry in manifest["models"].items():
        names.append(entry["file"])
        targets[target] = {"family": entry["family"], "model_file": entry["file"],
                           "last_label": entry["last_label"]}
        if entry["family"] == "lstm":
            names.append(entry["scaler_file"])
            targets[target]["preprocessing"] = entry["scaler_file"]
        else:
            targets[target]["preprocessing"] = f"manifest.json: models.{target}.features"
    outputs = {name: {"models": list(needed), "unit": unit, "limits": list(limits),
                      "experimental": name in inference.EXPERIMENTAL}
               for name, (needed, unit, limits, _) in inference.OUTPUTS.items()}
    return _write(Path(folder), [bundle / n for n in names], {
        "kind": "production champions",
        "bundle": manifest["version"],
        "training_cutoff": manifest["cutoff"],
        "train_start": manifest["train_start"],
        "targets": targets,
        "outputs": outputs,
        "experimental_outputs": list(inference.EXPERIMENTAL),
        "experimental_notice": "Rainfall outputs are unsuitable for warnings.",
        "evaluation": evaluation or "none: refitted on all readable history, so no holdout score",
        "inputs": "Open-Meteo gfs_seamless previous-day runs and CAMS global",
        "code": {"module": "src/forecasting/inference.py", "commit": code_commit},
        "dependencies": _versions("numpy", "pandas", "scikit-learn", "joblib", "torch"),
    })


def package_sarimax(models: Path, folder: Path, code_commit: str = "unknown") -> dict:
    """The eight SARIMAX JSON files and what is needed to rebuild their forecasts."""
    paths = [Path(models) / f"{name}.json" for name in SARIMAX_TARGETS]
    saved = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in paths}
    cutoffs = {m["cutoff"] for m in saved.values()}
    inputs = {json.dumps(m["input_sha256"], sort_keys=True) for m in saved.values()}
    if len(cutoffs) != 1 or len(inputs) != 1:
        raise RegistryError("the SARIMAX models were not fitted on the same data")
    configuration = {
        name: {"order": m["order"], "seasonal_order": m["seasonal_order"],
               "exogenous_columns": m["columns"], "scaling": m["scaling"],
               "parameters": m["params"], "status": m["status"],
               "label_delay_hours": baselines.DELAY_HOURS[_label(name)],
               "clip": list(sarimax.BOUNDS.get(name, (None, None)))}
        for name, m in saved.items()}
    return _write(Path(folder), paths, {
        "kind": "challengers, not used in production",
        "training_cutoff": cutoffs.pop(),
        "train_start": str(TRAIN_START),
        "embargo_hours": EMBARGO_HOURS,
        "configuration": configuration,
        "reconstruction": [
            "A file holds parameters and scaling, not the filter state.",
            "Call sarimax.forecast with the file's contents (src/forecasting/sarimax.py).",
            "History: the target's hourly values from train_start to the newest published "
            "hour (issue time minus label_delay_hours).",
            "History exogenous values: previous_day1 gfs_seamless for the same hours.",
            "Future exogenous values: the GFS run available at the issue time.",
            "Calendar terms are computed by sarimax.exog. Wind direction comes from u and v.",
            "Precipitation gives an amount only, no rain probability.",
        ],
        "historical_inputs": {
            "files_sha256": json.loads(inputs.pop()),
            "not_included": "history CSVs from scripts/backfill_history.py (ERA5, CAMS, "
                            "previous GFS runs)",
        },
        "code": {"module": "src/forecasting/sarimax.py", "commit": code_commit},
        "dependencies": _versions("numpy", "pandas", "statsmodels"),
    })


def _label(name: str) -> str:
    return "temperature_c" if name.startswith("wind_") else name


def describe(info: dict) -> str:
    text = (f"{info['kind']}; training cutoff {info['training_cutoff']}; "
            f"fingerprint={info['fingerprint']}; see registry.json.")
    if info.get("experimental_outputs"):
        text += f" Experimental: {', '.join(info['experimental_outputs'])}."
    return text


def register(registry, name: str, folder: Path) -> tuple[int, bool]:
    """(version, created). Nothing is uploaded if these files are registered.

    The version is always explicit: one more than the highest stored.
    """
    info = json.loads((Path(folder) / INFO).read_text(encoding="utf-8"))
    stored = registry.get_models(name) or []
    marker = f"fingerprint={info['fingerprint']}"
    same = [m.version for m in stored if marker in (m.description or "")]
    if same:
        return max(same), False
    version = max((m.version for m in stored), default=0) + 1
    model = registry.python.create_model(name=name, version=version,
                                         description=describe(info))
    model.save(str(Path(folder).resolve()), keep_original_files=True)
    return version, True


def verify_files(folder: Path, pin: dict) -> dict:
    """Every pinned file is present, unchanged, and nothing else is there."""
    folder = Path(folder)
    found = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    expected = set(pin["files"]) | {INFO}
    if found != expected:
        raise RegistryError(f"files differ: missing {sorted(expected - found)}, "
                            f"unexpected {sorted(found - expected)}")
    changed = [n for n, h in pin["files"].items() if digest(folder / n) != h]
    if changed:
        raise RegistryError(f"hash mismatch: {changed}")
    return json.loads((folder / INFO).read_text(encoding="utf-8"))


def download(registry, name: str, pin: dict, folder: Path) -> Path:
    """Fetch the pinned version into an empty folder and check it."""
    model = registry.get_model(name, version=pin["version"])
    if model is None:
        raise RegistryError(f"{name} version {pin['version']} is not registered")
    folder = Path(folder)
    model.download(local_path=str(folder))
    verify_files(folder, pin)
    return folder


def load_champions(registry, pins: dict, folder: Path) -> "inference.Bundle":
    return inference.Bundle.load(download(registry, CHAMPION_NAME, pins[CHAMPION_NAME], folder))
