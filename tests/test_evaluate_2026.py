"""Offline tests for the retrospective evaluation helpers. Synthetic data."""

import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "torch"))
if HAS:
    import numpy as np
    import pandas as pd

    from scripts import evaluate_2026, train_sarimax


@unittest.skipUnless(HAS, "training packages not installed")
class EvaluationTests(unittest.TestCase):
    def test_climatology_ignores_values_after_the_cutoff(self):
        times = pd.date_range("2025-01-01", "2026-03-01", freq="h", tz="UTC")
        reference = pd.DataFrame({"temperature_c": 20.0}, index=times)
        cutoff = pd.Timestamp("2026-01-01", tz="UTC")
        reference.loc[cutoff - pd.Timedelta(days=5):] = 99.0  # not readable or later
        out = evaluate_2026.climatology(reference, "temperature_c", cutoff, times[-48:])
        np.testing.assert_array_equal(out, 20.0)

    def test_order_selection_rows_are_readable_at_the_first_fold(self):
        cutoff = pd.Timestamp("2025-01-01", tz="UTC")
        times = pd.Series(cutoff - pd.to_timedelta([2000, 143, 80, 1], unit="h"))
        targets = pd.DataFrame({"issue_time": times, "target_time": times,
                                "target_temperature_c": 1.0, "target_us_aqi": 1.0})
        np.testing.assert_array_equal(
            train_sarimax.selection_mask(targets, "temperature_c"), [True, False, False, False])
        np.testing.assert_array_equal(
            train_sarimax.selection_mask(targets, "us_aqi"), [True, True, True, False])


if __name__ == "__main__":
    unittest.main()
