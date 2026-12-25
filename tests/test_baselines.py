"""Offline tests for feature selection and the baselines. Synthetic data."""

import importlib.util
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS_PANDAS = importlib.util.find_spec("pandas") is not None
HAS_ARROW = importlib.util.find_spec("pyarrow") is not None
if HAS_PANDAS:
    import numpy as np
    import pandas as pd

    from src.data import splits
    from src.forecasting import baselines, dataset, features, selection
    from tests.test_features import index, raw_cams, raw_era5, raw_forecast


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.reference = baselines.reference_table(raw_era5(), raw_cams())
        day = lambda d: datetime(2025, 1, d, tzinfo=timezone.utc)
        self.folds = (("a", day(10), day(15)), ("b", day(15), day(20)))

    def test_seasonal_and_persistence_take_the_right_hours(self):
        # Temperature is the hour number, so the error is the age of the value used.
        out = baselines.evaluate(self.reference, folds=self.folds)
        row = out[(out["metric"] == "temperature_c") & (out["fold"] == "all")]
        mae = row.set_index(["baseline", "horizon_h"])["mae"]
        for h in (1, 12, 24):
            self.assertEqual(mae["seasonal_naive", h], 24)
            self.assertEqual(mae["persistence", h], 144 + h)
        aqi = out[(out["metric"] == "us_aqi") & (out["fold"] == "all")
                  & (out["baseline"] == "persistence")].set_index("horizon_h")["mae"]
        self.assertEqual(aqi[24], 48)

    def test_pooled_rows_and_evaluation_stay_inside_the_folds(self):
        out = baselines.evaluate(self.reference, folds=self.folds)
        n = out[(out["metric"] == "us_aqi") & (out["baseline"] == "persistence")
                & (out["horizon_h"] == 24)].set_index("fold")["n"]
        self.assertEqual((n["a"], n["b"], n["all"]), (96, 96, 192))
        self.assertTrue(all(end <= splits.TEST_START for _, _, end in splits.VALIDATION_FOLDS))

    def test_seasonal_naive_is_not_operational(self):
        issue = index()[500:600]
        for name in ("temperature_c", "us_aqi"):
            for h in features.HORIZONS:
                used = issue + features.HOUR * (h - baselines.SEASONAL_HOURS)
                self.assertFalse(baselines.published_by(used, issue, name))
            newest = issue - features.HOUR * baselines.DELAY_HOURS[name]
            self.assertTrue(baselines.published_by(newest, issue, name))

    def test_direction_is_circular_and_skips_calm(self):
        scores = baselines.direction_scores(
            np.array([350.0, 10.0, 180.0]), np.array([10.0, 350.0, 0.0]),
            np.array([3.0, 3.0, 0.5]))
        self.assertEqual((scores["n"], scores["mae"], scores["rmse"]), (2, 20.0, 20.0))

    def test_rain_scores(self):
        scores = baselines.rain_scores(np.array([1.0, 1.0, 0.0, 0.0]),
                                       np.array([1.0, 0.0, 1.0, 0.0]))
        self.assertEqual((scores["precision"], scores["recall"], scores["f1"], scores["brier"]),
                         (0.5, 0.5, 0.5, 0.5))
        dry = baselines.rain_scores(np.zeros(3), np.zeros(3))
        self.assertTrue(np.isnan(dry["precision"]) and np.isnan(dry["f1"]))


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class SelectionTests(unittest.TestCase):
    def test_constant_and_redundant_columns_are_removed(self):
        x = np.arange(100, dtype="float32")
        noise = np.random.default_rng(0).normal(size=100).astype("float32")
        table = pd.DataFrame({"own": noise, "signal": x, "copy": 2 * x + 1,
                              "constant": np.ones(100, dtype="float32")})
        chosen = selection.select(table, pd.Series(x), ("own",), size=4)
        self.assertEqual(chosen[0], "own")
        self.assertEqual(len(set(chosen) & {"signal", "copy"}), 1)
        self.assertNotIn("constant", chosen)

    def build(self):
        times = index()[200:600]
        weather = dataset.weather_inputs(raw_forecast())
        issue = features.issue_features(weather, dataset.air_inputs(raw_cams()), times)
        horizon = features.horizon_features(weather, times)
        return issue, horizon, dataset.add_targets(horizon, raw_era5(), raw_cams())

    def test_later_rows_cannot_change_the_selection(self):
        issue, horizon, targets = self.build()
        cutoff = index()[500]
        before = selection.select_subsets(issue, horizon, targets, cutoff)
        changed = targets.copy()
        later = changed["target_time"] >= cutoff
        for name in selection.SELECT_TARGETS:
            changed.loc[later, f"target_{name}"] = -5.0
        issue = issue.copy()
        issue.loc[issue.index >= cutoff] = 7.0
        horizon = horizon.copy()
        horizon.loc[horizon["issue_time"] >= cutoff, "fc_temperature_c"] = 7.0
        self.assertEqual(selection.select_subsets(issue, horizon, changed, cutoff), before)
        for columns in before.values():
            self.assertLessEqual(len(columns), selection.SUBSET_SIZE)

    @unittest.skipUnless(HAS_ARROW, "pyarrow not installed")
    def test_loaded_matrix_equals_the_joined_table(self):
        issue, horizon, _ = self.build()
        columns = ["horizon_h", "wx_temperature_c_lag_1h", "fc_temperature_c"]
        rows = (horizon["horizon_h"] == 24).to_numpy()
        with tempfile.TemporaryDirectory() as folder:
            issue.to_parquet(Path(folder) / "issue_features.parquet")
            horizon.to_parquet(Path(folder) / "horizon_features.parquet", index=False)
            matrix = selection.load_matrix(Path(folder), columns, rows)
        expected = features.model_table(issue, horizon[rows])[columns].to_numpy("float32")
        self.assertEqual(matrix.dtype, np.float32)
        np.testing.assert_array_equal(matrix, expected)


if __name__ == "__main__":
    unittest.main()
