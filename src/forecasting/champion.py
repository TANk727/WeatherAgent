"""The champion bundle inference should use, with verified fallbacks.

    1. registry    the version the champion manifest names (or the committed pin
                   before any promotion), hashes checked
    2. cache       the last bundle that passed those checks on this machine
    3. local pin   models/production, only if it matches docs/model_registry.json

A bundle is returned only after every file matched its hash and it loaded.
Nothing is ever taken just because it is the newest.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from src.forecasting import inference, registry
from src.training import promotion

LAST = "last_verified.json"


class NoChampion(RuntimeError):
    pass


def _check(folder: Path, pin: dict) -> "inference.Bundle":
    """Pinned hashes first; only then may the bundle be opened."""
    changed = [n for n, h in pin["files"].items()
               if not (folder / n).is_file() or registry.digest(folder / n) != h]
    if changed:
        raise registry.RegistryError(f"hash mismatch: {changed}")
    return inference.Bundle.load(folder)


def _from_registry(store, pins: dict, cache: Path) -> tuple["inference.Bundle", dict]:
    with tempfile.TemporaryDirectory() as work:
        number, pin = promotion.champion_pin(store, pins, Path(work))
        folder = cache / pin["fingerprint"]
        try:
            bundle = _check(folder, pin)  # already downloaded and still intact
        except Exception:
            downloaded = registry.download(store, registry.CHAMPION_NAME, pin,
                                           Path(work) / "bundle")
            _check(downloaded, pin)
            shutil.rmtree(folder, ignore_errors=True)  # only a damaged cache copy
            shutil.copytree(downloaded, folder)
            bundle = _check(folder, pin)
    cache.mkdir(parents=True, exist_ok=True)
    (cache / LAST).write_text(json.dumps({"manifest_version": number, "pin": pin}),
                              encoding="utf-8")
    return bundle, {"source": "registry", "manifest_version": number,
                    "registry_version": pin["version"]}


def resolve(connect, pins: dict, cache: Path, local: Path) -> tuple["inference.Bundle", dict]:
    """(bundle, where it came from). `connect` returns the model registry, or
    is None to stay offline."""
    failures = []
    if connect is not None:
        try:
            return _from_registry(connect(), pins, Path(cache))
        except Exception as exc:  # SDK raises many types
            failures.append(f"registry: {type(exc).__name__}")
    try:
        saved = json.loads((Path(cache) / LAST).read_text(encoding="utf-8"))
        bundle = _check(Path(cache) / saved["pin"]["fingerprint"], saved["pin"])
        return bundle, {"source": "cache", "manifest_version": saved["manifest_version"],
                        "registry_version": saved["pin"]["version"], "failures": failures}
    except Exception as exc:
        failures.append(f"cache: {type(exc).__name__}")
    try:
        pin = pins[registry.CHAMPION_NAME]
        version = (Path(local) / "LATEST").read_text(encoding="utf-8").strip()
        bundle = _check(Path(local) / version, pin)
        return bundle, {"source": "local pinned bundle", "manifest_version": None,
                        "registry_version": pin["version"], "failures": failures}
    except Exception as exc:
        failures.append(f"local: {type(exc).__name__}")
    raise NoChampion("no verified champion bundle: " + "; ".join(failures))
