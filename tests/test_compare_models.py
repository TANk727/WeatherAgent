"""Offline tests for the model comparison helpers. Synthetic data."""

import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS = bool(importlib.util.find_spec("pandas"))
if HAS:
    import numpy as np
    import pandas as pd

    from scripts import compare_models


@unittest.skipUnless(HAS, "pandas not installed")
class CompareModelsTests(unittest.TestCase):
    def test_threshold_rows_must_be_readable_at_the_quarter_start(self):
        start = pd.Timestamp("2025-04-01", tz="UTC")
        rows = pd.DataFrame({"target_time": start - pd.to_timedelta([200, 143, 1, -1], unit="h")})
        np.testing.assert_array_equal(compare_models.earlier(rows, start),
                                      [True, False, False, False])

    def test_threshold_takes_the_best_f1_and_prefers_fewer_alarms(self):
        chance = np.array([0.1, 0.3, 0.6, 0.9])
        wet = np.array([False, False, True, True])
        self.assertEqual(compare_models.pick_threshold(chance, wet), 0.6)
        self.assertEqual(compare_models.yes_no(chance, wet, 0.6)["f1"], 1.0)


if __name__ == "__main__":
    unittest.main()
