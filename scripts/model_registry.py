"""Register models in Hopsworks and verify them by downloading.

    python scripts/model_registry.py champions            # package locally only
    python scripts/model_registry.py champions --write    # register, then verify
    python scripts/model_registry.py sarimax --write

Verification runs in a fresh process that downloads the pinned version and is
blocked from opening anything under models/. Its forecasts must equal those of
the local files. Pins are written to docs/model_registry.json only after that.
Registering unchanged files again uploads nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.config import load_settings  # noqa: E402
from src.feature_store.connection import connect  # noqa: E402
from src.forecasting import inference, live_inputs, registry  # noqa: E402

MODELS = ROOT / "models"
PINS = ROOT / "docs" / "model_registry.json"
NAMES = {"champions": registry.CHAMPION_NAME, "sarimax": registry.SARIMAX_NAME}
# Last Friday of the SARIMAX models' own final validation quarter.
SARIMAX_ISSUE = pd.Timestamp("2025-12-26 00:00", tz="UTC")


def block_folder(folder: Path) -> None:
    """Make opening any file under `folder` fail in this process."""
    barred = os.path.normcase(os.path.realpath(folder)) + os.sep

    def hook(event: str, args: tuple) -> None:
        if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
            path = os.path.normcase(os.path.realpath(os.fsdecode(args[0])))
            if path.startswith(barred):
                raise PermissionError("original model files are blocked in this process")

    sys.addaudithook(hook)


def champion_result(bundle: inference.Bundle, inputs: Path) -> dict:
    saved = pd.read_pickle(inputs)  # written by the parent in the same run
    result = bundle.forecast(saved["weather"], saved["air"], saved["issue"], now=saved["now"])
    result.pop("generated_at")
    return result


def sarimax_result(folder: Path) -> dict:
    """24 horizons per target at one issue time, from the model files in `folder`."""
    from scripts.train_sarimax import Data

    data, out = Data(), {}
    for name in registry.SARIMAX_TARGETS:
        meta = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
        mask = (data.targets["issue_time"] == SARIMAX_ISSUE).to_numpy()
        values = data.predict(name, meta, mask, SARIMAX_ISSUE + pd.Timedelta(hours=25))
        out[name] = [None if np.isnan(v) else float(v) for v in values]
    return out


def child(kind: str, work: Path) -> int:
    """The fresh process: download, check hashes, forecast."""
    block_folder(MODELS)
    try:
        next(MODELS.rglob("*.json")).read_bytes()
    except PermissionError:
        pass
    else:
        raise RuntimeError("the block on models/ is not working")
    pin = json.loads((work / "pin.json").read_text(encoding="utf-8"))
    store = connect(load_settings()).get_model_registry()
    start = time.perf_counter()
    folder = registry.download(store, NAMES[kind], pin, work / "download")
    seconds = time.perf_counter() - start
    if kind == "champions":
        result = champion_result(inference.Bundle.load(folder), work / "inputs.pkl")
    else:
        result = sarimax_result(folder)
    (work / "result.json").write_text(
        json.dumps({"download_seconds": round(seconds, 1), "result": result}), encoding="utf-8")
    return 0


def package(kind: str, folder: Path) -> tuple[dict, Path]:
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                            capture_output=True, text=True).stdout.strip() or "unknown"
    if kind == "champions":
        version = (MODELS / "production" / "LATEST").read_text(encoding="utf-8").strip()
        source = MODELS / "production" / version
        return registry.package_champions(source, folder, commit), source
    source = MODELS / "sarimax"
    return registry.package_sarimax(source, folder, commit), source


def verify(kind: str, pin: dict, source: Path, work: Path) -> dict:
    """Compare the child's forecasts from the download with the local files'."""
    (work / "pin.json").write_text(json.dumps(pin), encoding="utf-8")
    if kind == "champions":
        settings = load_settings()
        now = pd.Timestamp.now(tz="UTC")
        weather, air = live_inputs.load_live(settings.city_lat, settings.city_lon)
        pd.to_pickle({"weather": weather, "air": air, "issue": now.floor("h"), "now": now},
                     work / "inputs.pkl")
        local = champion_result(inference.Bundle.load(source), work / "inputs.pkl")
    else:
        local = sarimax_result(source)
    subprocess.run([sys.executable, __file__, kind, "--child", str(work)], check=True, cwd=ROOT)
    remote = json.loads((work / "result.json").read_text(encoding="utf-8"))
    if remote["result"] != json.loads(json.dumps(local)):
        raise RuntimeError("forecasts from the downloaded files differ from the local ones")
    if kind == "champions":
        rows = local["forecasts"]
        states = [v["status"] for r in rows for v in r["values"].values()]
        detail = {"horizons": len(rows), "values": len(states),
                  "unavailable": states.count("unavailable"),
                  "experimental": states.count("experimental"), "status": local["status"]}
    else:
        values = [v for series in local.values() for v in series]
        detail = {"targets": len(local), "values": len(values), "missing": values.count(None)}
    return {"download_seconds": remote["download_seconds"], "parity": "exact", **detail}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=sorted(NAMES))
    parser.add_argument("--write", action="store_true", help="register and verify")
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        return child(args.kind, args.child)
    name = NAMES[args.kind]
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        info, source = package(args.kind, work / "package")
        files = [p for p in (work / "package").iterdir()]
        size = sum(p.stat().st_size for p in files)
        print(f"{name}: {len(files)} files, {size} bytes, fingerprint {info['fingerprint']}")
        if not args.write:
            return 0
        store = connect(load_settings()).get_model_registry()
        start = time.perf_counter()
        version, created = registry.register(store, name, work / "package")
        print(f"version {version} {'registered' if created else 'already registered'} "
              f"({time.perf_counter() - start:.0f} s)")
        pin = {"version": version, "fingerprint": info["fingerprint"], "files": info["files"]}
        report = verify(args.kind, pin, source, work)
        pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.exists() else {}
        pins[name] = pin
        PINS.write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"model": name, "version": version, "bytes": size, **report}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
