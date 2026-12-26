"""Offline tests for the SARIMAX pipeline. Synthetic data."""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "statsmodels"))
if HAS:
    import numpy as np
    import pandas as pd

    from src.forecasting import sarimax


@unittest.skipUnless(HAS, "statsmodels not installed")
class SarimaxTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(0)
        times = pd.date_range("2024-02-01", periods=600, freq="h", tz="UTC")
        fc = pd.DataFrame({"fc_temperature_c": 25 + rng.normal(size=600)}, index=times)
        self.x = sarimax.exog(fc, times, "temperature_c")
        noise = np.zeros(600)
        for i in range(1, 600):
            noise[i] = 0.7 * noise[i - 1] + rng.normal(scale=0.3)
        self.y = fc["fc_temperature_c"].to_numpy() + noise
        self.meta = sarimax.fit(self.y[:400], self.x.iloc[:400], (1, 0, 0), (1, 0, 0, 24))

    def predict(self, meta, y):
        newest = np.array([420, 420, 500])
        steps = np.array([1, 30, 168])
        return sarimax.forecast(meta, y, self.x, newest, self.x.iloc[newest + steps - 100 * (steps > 100)],
                                steps)

    def test_matches_statsmodels_forecast(self):
        factors = self.meta["scaling"]
        values = sarimax.scale(self.x, factors)
        model = sarimax._model(self.y[:421], values[:421], (1, 0, 0), (1, 0, 0, 24))
        expected = model.filter(np.asarray(self.meta["params"])).forecast(30, exog=values[421:451])
        got = sarimax.forecast(self.meta, self.y, self.x, np.array([420, 420]),
                               self.x.iloc[[421, 450]], np.array([1, 30]))
        np.testing.assert_allclose(got, [expected[0], expected[29]])

    def test_later_observations_are_not_used_and_reload_is_identical(self):
        changed = self.y.copy()
        changed[501:] += 100
        before = self.predict(self.meta, self.y)
        np.testing.assert_array_equal(before, self.predict(self.meta, changed))
        np.testing.assert_array_equal(
            before, self.predict(json.loads(json.dumps(self.meta)), self.y))

    def test_missing_exogenous_value_gives_no_forecast(self):
        future = self.x.iloc[[421]].copy()
        future["temperature_c"] = np.nan
        out = sarimax.forecast(self.meta, self.y, self.x, np.array([420]), future, np.array([1]))
        self.assertTrue(np.isnan(out[0]))


if __name__ == "__main__":
    unittest.main()
