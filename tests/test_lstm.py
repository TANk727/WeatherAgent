"""Offline tests for the LSTM pipeline. Synthetic data."""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "torch"))
if HAS:
    import numpy as np
    import pandas as pd

    from scripts import train_lstm
    from src.forecasting import lstm

HOURS = 24 * 220


@unittest.skipUnless(HAS, "torch not installed")
class LstmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(0)
        times = pd.date_range("2024-02-01", periods=HOURS, freq="h", tz="UTC", name="issue_time")
        issue = pd.DataFrame(rng.normal(size=(HOURS, len(lstm.SEQUENCE))), index=times,
                             columns=list(lstm.SEQUENCE)).astype("float32")
        issue.iloc[100, 0] = np.nan
        step = np.tile(np.arange(1, 25), HOURS)
        base = pd.DataFrame({"issue_time": times.repeat(24), "horizon_h": step})
        base["target_time"] = base["issue_time"] + pd.to_timedelta(base["horizon_h"], unit="h")
        cls.horizon = base.assign(fc_temperature_c=rng.normal(size=len(base)).astype("float32"))
        targets = base.copy()
        targets["target_temperature_c"] = 25 + 2 * cls.horizon["fc_temperature_c"]
        targets["target_precipitation_mm"] = np.maximum(cls.horizon["fc_temperature_c"], 0)
        cls.arrays = lstm.Arrays(issue, cls.horizon, targets)
        cls.cutoff = times[-1]
        cls.config = {**lstm.CONFIG, "hidden": 4}

    def fitted(self, name, epochs=2):
        mask = self.arrays.training(name, self.cutoff)
        scaler = lstm.fit_scaler(self.arrays, name, mask)
        net, history = lstm.fit(self.arrays, name, scaler, mask, epochs, config=self.config)
        return net, scaler, history

    def test_windows_end_at_the_issue_time(self):
        values = np.arange(100)[:, None]
        cut = lstm.windows(values, np.array([47, 99]))
        self.assertEqual(cut.shape, (2, 48, 1))
        self.assertEqual([cut[0, 0, 0], cut[0, -1, 0], cut[1, -1, 0]], [0, 47, 99])
        with self.assertRaises(ValueError):
            lstm.windows(values, np.array([46]))

    def test_inner_split_is_chronological_and_readable(self):
        inner, validation = train_lstm.inner_masks(self.arrays, "temperature_c", self.cutoff)
        self.assertTrue(inner.any() and validation.any())
        self.assertFalse((inner & validation).any())
        target = pd.DatetimeIndex(
            self.arrays.targets["target_time"]).tz_localize(None).to_numpy().reshape(-1, 24)
        start = self.arrays.times[np.flatnonzero(validation.any(axis=1))[0]]
        delay = np.timedelta64(144, "h")
        self.assertLessEqual(target[inner].max() + delay, start.tz_localize(None).to_datetime64())
        self.assertLessEqual(target[validation].max() + delay, self.cutoff.tz_localize(None).to_datetime64())

    def test_later_inputs_do_not_change_a_forecast_and_reload_is_identical(self):
        net, scaler, _ = self.fitted("temperature_c")
        issues = np.array([200, 300])
        before = lstm.predict(net, self.arrays, "temperature_c", scaler, issues)
        self.assertEqual(before.shape, (2, 24))
        kept = self.arrays.sequence.copy()
        self.arrays.sequence[301:] += 100
        try:
            np.testing.assert_array_equal(
                before, lstm.predict(net, self.arrays, "temperature_c", scaler, issues))
        finally:
            self.arrays.sequence[:] = kept
        meta = {"scaler": scaler, "config": self.config}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "model.pt"
            train_lstm.save(net, meta, path)
            again, stored = train_lstm.load(path, "cpu")
            np.testing.assert_array_equal(before, lstm.predict(
                again, self.arrays, "temperature_c", stored["scaler"], issues))

    def test_rainfall_is_never_negative(self):
        net, scaler, _ = self.fitted("precipitation_mm", epochs=1)
        out = lstm.predict(net, self.arrays, "precipitation_mm", scaler, np.arange(47, 300))
        self.assertGreaterEqual(out.min(), 0)


if __name__ == "__main__":
    unittest.main()
