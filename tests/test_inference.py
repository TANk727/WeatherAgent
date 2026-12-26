"""Offline tests for local champion inference. Synthetic data and tiny models."""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "sklearn", "torch"))
if HAS:
    import numpy as np
    import pandas as pd

    from src.forecasting import features, forest, inference, lstm

NOW = "2026-03-10T12:00:00+00:00"


def inputs():
    rng = np.random.default_rng(0)
    times = pd.date_range("2026-02-20", "2026-03-13", freq="h", tz="UTC")
    ranges = {"temperature_2m": (20, 30), "relative_humidity_2m": (40, 80),
              "precipitation": (0, 1), "wind_speed_10m": (0, 6), "wind_direction_10m": (0, 360)}
    weather = pd.DataFrame({f"{n}_d{d}": rng.uniform(*ranges[n], len(times))
                            for n in features.WEATHER_VARS for d in features.LEADS}, index=times)
    air = pd.DataFrame({n: rng.uniform(1, 10, len(times)) for n in features.AIR_VARS.values()},
                       index=times)
    return weather, air


def make_bundle(folder: Path) -> None:
    import torch

    weather, _ = inputs()
    horizon = features.horizon_features(weather, pd.DatetimeIndex([pd.Timestamp(NOW)]))
    known = [c for c in horizon.columns if c not in ("issue_time", "target_time", "horizon_h")]
    rng = np.random.default_rng(1)
    models = {}
    for name, family in inference.CHAMPIONS.items():
        entry = {"family": family, "cutoff": NOW, "last_label": NOW}
        if family == "random_forest":
            columns = ["fc_temperature_c", "horizon_h"]
            y = (rng.random(50) > 0.5).astype("float32") if name in forest.CLASSIFIERS \
                else rng.uniform(1, 10, 50).astype("float32")
            path = folder / f"{name}.joblib"
            forest.save(forest.fit(name, rng.random((50, 2)).astype("float32"), y, 50,
                                   {**forest.PARAMS, "n_estimators": 2}), path)
            entry["features"] = columns
        else:
            torch.manual_seed(0)
            width = len(known) + 1
            meta = {"target": name, "config": {**lstm.CONFIG, "hidden": 4},
                    "sequence": list(lstm.SEQUENCE), "horizon": [*known, "horizon_fraction"],
                    "scaler": {"sequence": [[0] * len(lstm.SEQUENCE), [1] * len(lstm.SEQUENCE)],
                               "horizon": [[0] * width, [1] * width], "target": [5.0, 1.0]}}
            path = folder / f"{name}.pt"
            torch.save(lstm.build(width, 4).state_dict(), path)
            scaler = path.with_suffix(".json")
            scaler.write_text(json.dumps(meta), encoding="utf-8")
            entry.update(scaler_file=scaler.name, scaler_sha256=inference.digest(scaler))
        entry.update(file=path.name, sha256=inference.digest(path))
        models[name] = entry
    (folder / "manifest.json").write_text(json.dumps(
        {"version": "test", "cutoff": NOW, "models": models}), encoding="utf-8")


@unittest.skipUnless(HAS, "training packages not installed")
class InferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        make_bundle(Path(cls.folder.name))
        cls.bundle = inference.Bundle.load(cls.folder.name)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def run_forecast(self, weather=None, air=None, issue=NOW, now=NOW):
        base_weather, base_air = inputs()
        return self.bundle.forecast(base_weather if weather is None else weather,
                                    base_air if air is None else air, issue, now=now)

    def column(self, result, output, key="value"):
        return [row["values"][output][key] for row in result["forecasts"]]

    def test_every_output_for_24_horizons_within_limits(self):
        result = self.run_forecast()
        self.assertEqual([r["horizon_h"] for r in result["forecasts"]], list(range(1, 25)))
        for output, (_, _, (low, high), _) in inference.OUTPUTS.items():
            for value in self.column(result, output):
                self.assertTrue(low <= value <= high, output)
        self.assertEqual(set(self.column(result, "rainfall_mm", "status")), {"experimental"})
        self.assertFalse(result["stale"])
        self.assertIn("unsuitable for warnings", result["notice"])
        self.assertEqual(result["provenance"]["bundle"], "test")

    def test_reloading_gives_the_same_forecast(self):
        again = inference.Bundle.load(self.folder.name)
        weather, air = inputs()
        self.assertEqual(again.forecast(weather, air, NOW, now=NOW)["forecasts"],
                         self.run_forecast()["forecasts"])

    def test_missing_forecast_hour_is_unavailable_not_filled(self):
        weather, _ = inputs()
        target = pd.Timestamp(NOW) + pd.Timedelta(hours=5)
        weather.loc[target, ["temperature_2m_d1", "temperature_2m_d2"]] = np.nan
        result = self.run_forecast(weather=weather)
        self.assertIsNone(self.column(result, "temperature_c")[4])
        self.assertEqual(self.column(result, "us_aqi", "status")[4], "unavailable")
        self.assertIsNotNone(self.column(result, "temperature_c")[0])
        self.assertEqual(result["status"], "degraded")

    def test_missing_air_history_makes_air_outputs_unavailable(self):
        _, air = inputs()
        result = self.run_forecast(air=air.loc[:pd.Timestamp(NOW) - pd.Timedelta(hours=30)])
        self.assertEqual(set(self.column(result, "uv_index", "status")), {"unavailable"})
        self.assertEqual(set(self.column(result, "temperature_c", "status")), {"degraded"})

    def test_stale_issue_time_and_impossible_values_are_reported(self):
        weather, _ = inputs()
        weather.iloc[5, 0] = 900.0
        result = self.run_forecast(weather=weather, now="2026-03-10T18:00:00+00:00")
        self.assertTrue(result["stale"])
        self.assertTrue(any("outside limits" in w for w in result["warnings"]))

    def test_bad_timestamps_are_refused(self):
        weather, _ = inputs()
        with self.assertRaises(ValueError):
            self.run_forecast(issue="2026-03-10T13:00:00+00:00")  # after now
        with self.assertRaises(ValueError):
            self.run_forecast(issue="2026-03-10T12:30:00+00:00")
        with self.assertRaises(ValueError):
            self.run_forecast(issue="2026-03-10T12:00:00")
        with self.assertRaises(ValueError):
            self.run_forecast(weather=weather.tz_localize(None))

    def test_a_changed_model_file_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            make_bundle(Path(folder))
            with (Path(folder) / "us_aqi.pt").open("ab") as handle:
                handle.write(b"x")
            with self.assertRaises(ValueError):
                inference.Bundle.load(folder)


if __name__ == "__main__":
    unittest.main()
