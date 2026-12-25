"""Offline tests for feature engineering. Synthetic data, no network."""

import importlib.util
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS_PANDAS = importlib.util.find_spec("pandas") is not None
if HAS_PANDAS:
    import numpy as np
    import pandas as pd

    from src.data import splits
    from src.data.openmeteo import AIR_UNITS, LEAD_UNITS
    from src.forecasting import dataset, live_inputs
    from src.forecasting import features as f

START = "2025-01-01"
HOURS = 24 * 30


def index():
    return pd.date_range(START, periods=HOURS, freq="h", tz="UTC")


def raw_forecast():
    """Columns as in the processed forecast CSV. Values identify hour and lead."""
    n = np.arange(HOURS, dtype="float64")
    return pd.DataFrame({
        f"{name}_previous_day{d}": (n % 360 if "direction" in name else n + 1000 * d + 10 * i)
        for i, name in enumerate(f.WEATHER_VARS) for d in f.LEADS
    }, index=index())


def raw_cams():
    n = np.arange(HOURS, dtype="float64")
    return pd.DataFrame({name: n + 100 * i for i, name in enumerate(f.AIR_VARS)}, index=index())


def raw_era5():
    n = np.arange(HOURS, dtype="float64")
    return pd.DataFrame({
        "temperature_2m": n, "relative_humidity_2m": n % 100,
        "precipitation": np.where(n % 5 == 0, 0.5, 0.0),
        "wind_speed_10m": np.full(HOURS, 2.0), "wind_direction_10m": np.full(HOURS, 90.0),
    }, index=index())


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.weather = dataset.weather_inputs(raw_forecast())
        self.air = dataset.air_inputs(raw_cams())
        self.i = 400  # well past every lag and window
        self.t = index()[self.i]
        self.times = pd.DatetimeIndex([self.t])

    def build(self, weather=None, air=None, times=None):
        weather = self.weather if weather is None else weather
        air = self.air if air is None else air
        times = self.times if times is None else times
        return f.issue_features(weather, air, times), f.horizon_features(weather, times)

    def test_lags_rolling_changes_and_accumulation(self):
        row = self.build()[0].iloc[0]
        base = self.i + 1000  # temperature, day 1
        for k in (0, *f.LAGS):
            self.assertEqual(row[f"wx_temperature_c_lag_{k}h"], base - k)
        self.assertEqual(row["wx_temperature_c_roll_6h_mean"], base - 2.5)
        self.assertEqual(row["wx_temperature_c_roll_6h_min"], base - 5)
        self.assertEqual(row["wx_temperature_c_change_24h"], 1.0)
        rain = self.i + 1000 + 10 * 2
        self.assertEqual(row["wx_precipitation_mm_sum_3h"], 3 * rain - 3)

    def test_air_lags_count_back_from_the_delayed_hour(self):
        row = self.build()[0].iloc[0]
        anchor = self.i - f.AIR_DELAY_HOURS
        self.assertEqual(f.AIR_DELAY_HOURS, 24)
        self.assertEqual(row["aq24_us_aqi_lag_0h"], anchor)
        self.assertEqual(row["aq24_us_aqi_lag_168h"], anchor - 168)
        self.assertEqual(row["aq24_us_aqi_roll_3h_max"], anchor)

    def test_cyclical_time_uses_karachi_time_and_wind_is_vectors(self):
        row = self.build(times=pd.DatetimeIndex(["2025-01-20T13:00Z"]))[0].iloc[0]
        self.assertAlmostEqual(row["issue_hour_sin"], -1.0, places=5)  # 18:00 local
        u, v = f.wind_components(2.0, 90.0)  # from the east: blowing west
        self.assertAlmostEqual(u, -2.0)
        self.assertAlmostEqual(v, 0.0)

    def test_lead_day_matches_the_availability_rule(self):
        times = index()[200:248]
        for h in f.HORIZONS:
            expected = [splits.usable_lead_day(t.to_pydatetime(), h) for t in times]
            self.assertEqual(list(f.lead_days(times, h)), expected)

    def test_horizon_rows_take_the_published_lead(self):
        horizon = self.build()[1]
        self.assertEqual(list(horizon["horizon_h"]), list(f.HORIZONS))
        for row in horizon.itertuples():
            target = self.i + row.horizon_h
            self.assertEqual(row.target_time, index()[target])
            self.assertEqual(row.fc_temperature_c, target + 1000 * row.fc_lead_day)
        self.assertEqual(set(horizon["fc_lead_day"]), {1.0, 2.0})
        last = horizon.iloc[-1]
        self.assertEqual(last["fc_precipitation_mm_sum_24h_to_target"],
                         last["fc_precipitation_mm_sum_to_target"])

    def test_values_published_after_issue_time_never_reach_a_feature(self):
        before = self.build()
        air, weather = self.air.copy(), self.weather.copy()
        air[air.index > self.t - pd.Timedelta(hours=24)] = -999.0
        for d in f.LEADS:
            published = ((weather.index - pd.Timedelta(hours=24 * d)).floor("6h")
                         + pd.Timedelta(hours=splits.GFS_PUBLICATION_DELAY_HOURS))
            late = [c for c in weather.columns if c.endswith(f"_d{d}")]
            weather.loc[published > self.t, late] = -999.0
        after = self.build(weather=weather, air=air)
        for a, b in zip(before, after):
            pd.testing.assert_frame_equal(a, b)

    def test_missing_values_stay_missing_and_are_flagged(self):
        weather, air = self.weather.copy(), self.air.copy()
        weather.loc[self.t - pd.Timedelta(hours=3)] = np.nan
        air.loc[self.t - pd.Timedelta(hours=24)] = np.nan
        row = self.build(weather=weather, air=air)[0].iloc[0]
        self.assertTrue(np.isnan(row["wx_temperature_c_lag_3h"]))
        self.assertTrue(np.isnan(row["wx_precipitation_mm_sum_6h"]))
        self.assertEqual(row["wx_missing_lag_3h"], 1.0)
        self.assertEqual(row["wx_missing_lag_1h"], 0.0)
        self.assertEqual(row["aq24_missing_lag_0h"], 1.0)
        self.assertTrue(np.isnan(row["aq24_us_aqi_lag_0h"]))
        self.assertAlmostEqual(row["wx_coverage_6h"], 5 / 6, places=5)

    def test_training_and_single_hour_inference_agree(self):
        many = self.build(times=index()[300:500])
        one = self.build()
        table_many, table_one = f.model_table(*many), f.model_table(*one)
        same = table_many[table_many["issue_time"] == self.t].reset_index(drop=True)
        pd.testing.assert_frame_equal(same, table_one, check_exact=False, atol=1e-3)

    def test_live_loader_gives_the_same_features_as_history(self):
        forecast, cams = raw_forecast(), raw_cams()
        lead_units = {n: u for n, u in LEAD_UNITS.items() if "_previous_day" in n}

        def transport(url, headers, timeout):
            wanted = parse_qs(urlsplit(url).query)["hourly"][0].split(",")
            source = cams if "air-quality" in url else forecast
            units = AIR_UNITS if "air-quality" in url else lead_units
            body = {"hourly_units": {n: units[n] for n in wanted},
                    "hourly": {"time": [t.strftime("%Y-%m-%dT%H:%M") for t in source.index],
                               **{n: source[n].tolist() for n in wanted}}}
            return 200, json.dumps(body).encode()

        weather, air = live_inputs.load_live(24.86, 67.0, transport=transport)
        for a, b in zip(self.build(), self.build(weather=weather, air=air)):
            pd.testing.assert_frame_equal(a, b)


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class TargetTests(unittest.TestCase):
    def targets(self, era5=None):
        horizon = f.horizon_features(dataset.weather_inputs(raw_forecast()), index()[100:700])
        return dataset.add_targets(horizon, raw_era5() if era5 is None else era5, raw_cams())

    def test_targets_align_with_target_time(self):
        out = self.targets()
        offset = (out["target_time"] - index()[0]) // pd.Timedelta(hours=1)
        inside = out["target_temperature_c"].notna()
        np.testing.assert_array_equal(out["target_temperature_c"][inside], offset[inside])
        np.testing.assert_array_equal(out["target_us_aqi"][inside], offset[inside])
        np.testing.assert_array_equal(
            out["target_rain_occurrence"][inside], (offset[inside] % 5 == 0) * 1.0)
        self.assertAlmostEqual(out["target_wind_u_ms"].iloc[0], -2.0)

    def test_unavailable_future_labels_stay_empty(self):
        out = self.targets(era5=raw_era5().iloc[:300])
        late = out["target_time"] >= index()[300]
        self.assertTrue(out.loc[late, [f"target_{n}" for n in dataset.WEATHER_TARGETS]]
                        .isna().all().all())
        self.assertTrue(out.loc[late, "target_us_aqi"].notna().any())

    def test_training_uses_only_labels_readable_at_the_cutoff(self):
        out = self.targets()
        cutoff = index()[600]
        for name in dataset.TARGETS:
            used = out[dataset.training_mask(out, name, cutoff)]
            self.assertGreater(len(used), 0)
            self.assertLessEqual(used["target_time"].max() + dataset.LABEL_DELAY[name], cutoff)
            self.assertLess(used["target_time"].max(),
                            cutoff - timedelta(hours=splits.EMBARGO_HOURS))
            validation = out[dataset.evaluation_mask(out, name, cutoff, index()[700])]
            self.assertLess(used["issue_time"].max(), validation["issue_time"].min())

    def test_split_names_keep_2026_out_of_development(self):
        issue = pd.Series(pd.to_datetime(
            ["2024-01-10T00Z", "2025-06-01T00Z", "2025-12-31T12Z", "2026-01-01T00Z"], utc=True))
        names = dataset.split_names(issue, issue + pd.Timedelta(hours=24))
        self.assertEqual(list(names),
                         ["warmup", "development", "boundary", "retrospective_test"])


if __name__ == "__main__":
    unittest.main()
