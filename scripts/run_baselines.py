"""Phase 5A: feature subsets and naive baselines. Local only, no model training.

    python scripts/run_baselines.py

Reads data/processed/ (run build_features.py first) and writes
data/processed/baselines/. Validation is the four quarters of 2025; 2026 is not
used.
"""

from __future__ import annotations

import ctypes
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.data.splits import VALIDATION_FOLDS  # noqa: E402
from src.forecasting import baselines, dataset, selection  # noqa: E402

DATA = ROOT / "data" / "processed"
LOCAL = DATA / "features"
OUT = DATA / "baselines"


def peak_memory_mb() -> float:
    """Peak resident memory of this process."""
    if sys.platform != "win32":
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
            (name, ctypes.c_size_t) for name in (
                "peak", "working", "qpp", "qp", "qnpp", "qnp", "pagefile", "peak_pagefile")]

    counters = Counters(cb=ctypes.sizeof(Counters))
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.K32GetProcessMemoryInfo.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return counters.peak / 1024 ** 2


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    timings, start = {}, time.perf_counter()

    def lap(name: str) -> None:
        nonlocal start
        timings[name] = {"seconds": round(time.perf_counter() - start, 1),
                         "peak_mb_so_far": round(peak_memory_mb())}
        start = time.perf_counter()

    lap("imports")
    issue = pd.read_parquet(LOCAL / "issue_features.parquet")
    horizon = pd.read_parquet(LOCAL / "horizon_features.parquet")
    targets = pd.read_parquet(LOCAL / "targets.parquet")
    # Selected on what the first fold could train on, so no fold sees itself.
    cutoff = pd.Timestamp(VALIDATION_FOLDS[0][1])
    subsets = selection.select_subsets(issue, horizon, targets, cutoff)
    (OUT / "feature_subsets.json").write_text(json.dumps(
        {"selected_on_rows_before": str(cutoff), "subsets": subsets}, indent=2),
        encoding="utf-8")
    lap("feature_selection")

    forecast = baselines.forecast_columns(horizon)
    del issue, horizon
    reference = baselines.reference_table(
        dataset.read_csv(DATA / "era5_weather_hourly.csv"),
        dataset.read_csv(DATA / "cams_air_quality_hourly.csv"))
    metrics = baselines.evaluate(reference, forecast)
    metrics.to_csv(OUT / "metrics.csv", index=False)
    lap("baselines")

    # The largest matrix one model needs: every final-fit row of one target.
    rows = dataset.training_mask(targets, "temperature_c",
                                 pd.Timestamp("2026-01-01", tz="UTC")).to_numpy()
    matrix = selection.load_matrix(LOCAL, subsets["temperature_c"], rows)
    lap("load_one_training_matrix")
    timings["load_one_training_matrix"].update(
        shape=list(matrix.shape), matrix_mb=round(matrix.nbytes / 1e6, 1))
    (OUT / "benchmark.json").write_text(json.dumps(timings, indent=2), encoding="utf-8")

    print(json.dumps(timings, indent=2))
    print({name: len(columns) for name, columns in subsets.items()})
    pooled = metrics[(metrics["fold"] == "all") & metrics["horizon_h"].isin((1, 6, 12, 24))]
    with pd.option_context("display.width", 200, "display.max_rows", 200):
        print(pooled.drop(columns="fold").sort_values(["metric", "baseline", "horizon_h"])
              .round(3).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
