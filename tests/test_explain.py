"""SHAP explanations on tiny models and synthetic inputs. No network."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "sklearn", "torch", "shap"))
if HAS:
    import numpy as np

    from src.forecasting import explain, features, inference, lstm
    from tests.test_inference import NOW, inputs, make_bundle


@unittest.skipUnless(HAS, "requirements-explain.txt not installed")
class ExplainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        make_bundle(Path(cls.folder.name))
        cls.bundle = inference.Bundle.load(cls.folder.name)
        rng = np.random.default_rng(3)
        width = len(cls.bundle.models["us_aqi"][1]["horizon"])
        cls.background = (rng.uniform(0, 5, (3, lstm.STEPS, len(lstm.SEQUENCE))).astype("float32"),
                          rng.uniform(0, 5, (3, 24, width)).astype("float32"))

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def explained(self, weather=None, air=None):
        base_weather, base_air = inputs()
        return explain.explain(self.bundle, base_weather if weather is None else weather,
                               base_air if air is None else air, NOW, self.background,
                               now=NOW, permutations=2)

    def test_contributions_add_up_to_the_served_forecast(self):
        found = self.explained()["models"]
        self.assertEqual(set(found), set(inference.CHAMPIONS))
        weather, air = inputs()
        served = self.bundle.forecast(weather, air, NOW, now=NOW)["forecasts"]
        for output, (needed, _, (low, high), _) in inference.OUTPUTS.items():
            if len(needed) > 1:
                continue
            entry = found[needed[0]]
            total = np.clip(entry["base"] + entry["parts"].sum(axis=0), low, high)
            np.testing.assert_allclose(
                total, [r["values"][output]["value"] for r in served], atol=5e-3)
            self.assertEqual(entry["parts"].shape, (len(entry["groups"]), 24))

    def test_an_unavailable_forecast_is_not_explained(self):
        _, air = inputs()
        air.loc[air.index[-200:]] = np.nan
        found = self.explained(air=air)["models"]
        self.assertNotIn("us_aqi", found)
        self.assertNotIn("uv_index", found)
        self.assertIn("temperature_c", found)

    def test_an_input_the_model_ignores_gets_no_credit(self):
        net, meta = self.bundle.models["us_aqi"]
        sequence = self.background[0][0].copy()
        known = self.background[1][0]
        at = explain._positions(meta["sequence"])["Recent CAMS: UV"]
        # The background holds the same values, so switching them changes nothing.
        background = self.background[0].copy(), self.background[1]
        background[0][:, :, at] = sequence[None][:, :, at]
        entry = explain.explain_lstm("us_aqi", net, meta, sequence, known, background, 2)
        np.testing.assert_allclose(entry["parts"][entry["groups"].index("Recent CAMS: UV")], 0,
                                   atol=1e-6)

    def test_a_mismatch_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "miss the forecast"):
            explain._check("x", np.zeros(2), np.ones((3, 2)), np.zeros(2))

    def test_every_input_has_a_group(self):
        weather, air = inputs()
        at = weather.index[[-60]]
        issue = features.issue_features(weather, air, at)
        horizon = features.horizon_features(weather, at)
        names = [*features.feature_names(issue, horizon), "horizon_fraction"]
        groups = {explain.group_of(c) for c in names}
        self.assertLess(len(groups), 20)
        self.assertEqual(explain.group_of("aq24_no2_ugm3_roll_24h_max"), "Recent CAMS: gases")
        self.assertEqual(explain.group_of("fc_temperature_change_c"), "GFS forecast: temperature")


if __name__ == "__main__":
    unittest.main()
