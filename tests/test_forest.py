"""Offline tests for the Random Forest pipeline. Synthetic data."""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS_PANDAS = importlib.util.find_spec("pandas") is not None
HAS_SKLEARN = importlib.util.find_spec("sklearn") is not None
if HAS_PANDAS:
    import numpy as np
    import pandas as pd

    from src.forecasting import baselines, dataset, features, forest
    from tests.test_features import index, raw_cams, raw_era5, raw_forecast


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class ComparisonTests(unittest.TestCase):
    def setUp(self):
        horizon = features.horizon_features(
            dataset.weather_inputs(raw_forecast()), index()[300:348])
        self.rows = horizon[["issue_time", "horizon_h", "target_time"]]
        self.horizon = horizon
        self.lead = horizon["fc_lead_day"].to_numpy().astype(int)

    def test_availability_is_enforced(self):
        forest.check_availability(self.rows, self.lead)
        with self.assertRaises(ValueError):  # day 1 for every hour is too fresh at long h
            forest.check_availability(self.rows, np.ones(len(self.rows), dtype=int))
        with self.assertRaises(ValueError):
            forest.check_availability(self.rows, np.zeros(len(self.rows), dtype=int))

    def test_baselines_use_the_same_rows(self):
        reference = baselines.reference_table(raw_era5(), raw_cams())
        out = forest.reference_predictions(
            "temperature_c", self.rows, reference, self.horizon)
        self.assertEqual(set(out), {"seasonal_naive", "persistence", "gfs_forecast"})
        self.assertEqual(out["persistence"][0], 300 - 144)
        self.assertEqual(out["seasonal_naive"][0], 301 - 24)
        out["gfs_forecast"][3] = np.nan
        actual = np.zeros(len(self.rows))
        actual[5] = np.nan
        keep = forest.common_rows(out, actual)
        self.assertEqual(int((~keep).sum()), 2)

    def test_direction_and_rain_scores(self):
        np.testing.assert_allclose(
            forest.direction_from(np.array([-1.0, 0.0]), np.array([0.0, -1.0])), [90.0, 0.0])
        scores = forest.rain_scores(np.array([0.9, 0.6, 0.2, 0.0]), np.array([1.0, 0, 1, 0]))
        self.assertEqual((scores["precision"], scores["recall"]), (0.5, 0.5))
        self.assertAlmostEqual(scores["brier"], (0.01 + 0.36 + 0.64) / 4)


@unittest.skipUnless(HAS_PANDAS and HAS_SKLEARN, "scikit-learn not installed")
class ModelTests(unittest.TestCase):
    def test_fit_handles_gaps_and_reloads_identically(self):
        x = np.random.default_rng(0).normal(size=(200, 3)).astype("float32")
        x[::7, 1] = np.nan
        for name, y in (("temperature_c", x[:, 0]), ("rain_occurrence", (x[:, 0] > 0) * 1.0)):
            model = forest.fit(name, x, y, params={**forest.PARAMS, "n_estimators": 5})
            before = forest.predict(name, model, x)
            with tempfile.TemporaryDirectory() as folder:
                forest.save(model, Path(folder) / "m.joblib")
                after = forest.predict(name, forest.load(Path(folder) / "m.joblib"), x)
            np.testing.assert_array_equal(before, after)
        self.assertTrue(((before >= 0) & (before <= 1)).all())

    def test_missing_labels_are_refused(self):
        with self.assertRaises(ValueError):
            forest.fit("us_aqi", np.zeros((10, 2)), np.full(10, np.nan))


if __name__ == "__main__":
    unittest.main()
