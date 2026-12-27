"""Daily training: eligibility, fair comparison, promotion and failure safety."""

import json
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
    import pandas as pd

    from src.feature_store import engineered
    from src.forecasting import features, inference, registry
    from src.training import candidates, data, promotion, replay
    from tests.test_registry import FakeRegistry
except ImportError:  # training libraries are not installed
    promotion = None

ROOT = Path(__file__).resolve().parent.parent
CHAMPION_CUTOFF = "2026-12-26 19:00:00+00:00"


def stored_tables(start: str, hours: int):
    """Synthetic versions of the four Hopsworks groups."""
    times = pd.date_range(start, periods=hours, freq="h", tz="UTC")
    rng = np.random.default_rng(0)
    weather = pd.DataFrame(
        {f"{n}_d{d}": rng.uniform(1, 30, hours) for n in features.WEATHER_VARS
         for d in features.LEADS}, index=times)
    air = pd.DataFrame({n: rng.uniform(1, 90, hours) for n in features.AIR_VARS.values()},
                       index=times)
    issue, horizon = engineered.to_frames(
        features.issue_features(weather, air, times),
        features.horizon_features(weather, times), times[-1])
    era5 = pd.DataFrame({"event_time": times, "temperature_c": rng.uniform(15, 35, hours),
                         "relative_humidity_pct": rng.uniform(20, 90, hours),
                         "precipitation_mm": 0.0, "wind_speed_ms": rng.uniform(2, 6, hours),
                         "wind_direction_deg": rng.uniform(0, 360, hours)})
    cams = pd.DataFrame({"event_time": times, "us_aqi": rng.uniform(40, 200, hours),
                         "uv_index": rng.uniform(0, 8, hours),
                         **{f"{n}_ugm3": 1.0 for n in ("pm2_5", "pm10", "no2", "so2", "co", "o3")}})
    return issue, horizon, era5, cams


@unittest.skipIf(promotion is None, "training libraries not installed")
class WindowTests(unittest.TestCase):
    def window(self, now: str, label: str = "temperature_c"):
        return promotion.window(label, CHAMPION_CUTOFF, now, now)

    def test_no_comparison_until_enough_unseen_labels(self):
        early = self.window("2027-01-04 00:00+00:00")
        self.assertFalse(early.eligible)
        self.assertIn("insufficient unseen labels", early.reason)
        # ERA5 labels arrive 6 days late, air labels after 1 day.
        self.assertTrue(self.window("2027-01-10 23:00+00:00").eligible)
        self.assertTrue(self.window("2027-01-04 23:00+00:00", "us_aqi").eligible)
        self.assertFalse(self.window("2027-01-04 22:00+00:00", "us_aqi").eligible)

    def test_window_is_after_the_champion_cutoff_and_fully_labelled(self):
        span = self.window("2027-02-01 05:00+00:00")
        self.assertGreater(span.start, pd.Timestamp(CHAMPION_CUTOFF))
        self.assertEqual(span.end - span.start, pd.Timedelta(days=6))
        readable = pd.Timestamp("2027-02-01 05:00+00:00") - pd.Timedelta(days=6)
        self.assertLessEqual(span.end - features.HOUR + features.HOUR * 24, readable)

    def test_first_eligible_agrees_with_the_window_rule(self):
        for target, models in promotion.TARGETS.items():
            found = promotion.first_eligible(target, CHAMPION_CUTOFF)
            at, newest = found["labels_readable"], found["newest_label"]
            self.assertTrue(promotion.window(models[0], CHAMPION_CUTOFF, newest, at).eligible)
            self.assertFalse(promotion.window(models[0], CHAMPION_CUTOFF, newest,
                                              at - features.HOUR).eligible)
            self.assertGreaterEqual(found["first_refresh"], at)

    def test_the_rule_is_prospective(self):
        later = promotion.Rule(6, 4, 0.02, pd.Timestamp("2027-03-01", tz="UTC"))
        span = promotion.window("us_aqi", CHAMPION_CUTOFF, "2027-02-20 00:00+00:00",
                                "2027-02-20 00:00+00:00", later)
        self.assertFalse(span.eligible)
        with self.assertRaises(promotion.PromotionError):
            promotion.Rule(6, 7, 0.02, later.adopted_at)

    def test_retrospective_period_can_never_be_eligible(self):
        for month in range(1, 13):
            self.assertFalse(self.window(f"2026-{month:02d}-28 00:00+00:00").eligible)


@unittest.skipIf(promotion is None, "training libraries not installed")
class DataTests(unittest.TestCase):
    def test_gaps_stay_empty_and_unreadable_labels_are_dropped(self):
        issue, horizon, era5, cams = stored_tables("2025-03-01", 400)
        gap = issue["event_time"].iloc[200]
        issue = issue[issue["event_time"] != gap]
        horizon = horizon[horizon["event_time"] != gap]
        now = era5["event_time"].iloc[-1]
        frames = data.build(issue, horizon, era5, cams, now)
        self.assertEqual(len(frames.issue), 400)
        self.assertEqual(frames.stored_hours, 399)
        self.assertEqual(len(frames.horizon), 400 * 24)
        row = frames.horizon["issue_time"] == gap
        self.assertTrue((frames.horizon.loc[row, "fc_missing"] == 1).all())
        self.assertTrue(np.isnan(frames.issue.loc[gap, "wx_temperature_c_lag_0h"]))
        self.assertEqual(frames.issue.loc[gap, "wx_missing_lag_0h"], 1.0)
        labelled = frames.targets.dropna(subset=["target_temperature_c"])["target_time"]
        self.assertLessEqual(labelled.max(), now - pd.Timedelta(days=6))
        mask = candidates.training_rows(frames, "temperature_c",
                                        pd.Timestamp("2025-03-15", tz="UTC"))
        self.assertLessEqual(
            frames.targets.loc[mask, "target_time"].max(),
            pd.Timestamp("2025-03-09", tz="UTC"))


@unittest.skipIf(promotion is None, "training libraries not installed")
class DecisionTests(unittest.TestCase):
    def setUp(self):
        issue, horizon, era5, cams = stored_tables("2027-01-01", 24 * 9)
        self.frames = data.build(issue, horizon, era5, cams,
                                 pd.Timestamp("2027-02-01", tz="UTC"))
        start = pd.Timestamp("2027-01-01", tz="UTC")
        self.mask = ((self.frames.horizon["issue_time"] >= start)
                     & (self.frames.horizon["issue_time"] < start + promotion.RULE.window)).to_numpy()
        self.champion = np.where(self.mask, 1.0, np.nan)

    def decide(self, challengers, target="temperature_c"):
        return promotion.decide(self.frames, target, self.champion, challengers, self.mask)

    def test_only_a_clear_improvement_is_promoted(self):
        self.assertEqual(self.decide({"lstm": self.champion * 0.9})["promote"], "lstm")
        self.assertIsNone(self.decide({"lstm": self.champion * 0.99})["promote"])
        self.assertIsNone(self.decide({"lstm": self.champion * 1.2})["promote"])

    def test_every_model_is_scored_on_the_same_rows(self):
        partial = self.champion * 0.5
        partial[np.flatnonzero(self.mask)[:100]] = np.nan
        report = self.decide({"lstm": partial, "random_forest": self.champion * 0.9})
        self.assertEqual(report["rows"], int(self.mask.sum()) - 100)
        partial[np.flatnonzero(self.mask)[:1000]] = np.nan
        self.assertIn("too few rows", self.decide({"lstm": partial})["reason"])

    def test_one_good_day_is_not_enough(self):
        first = (self.frames.horizon["issue_time"]
                 < pd.Timestamp("2027-01-02", tz="UTC")).to_numpy()
        values = np.where(first, 0.0, self.champion * 1.01)
        self.assertIn("spread", self.decide({"lstm": values})["reason"])

    def test_sarimax_is_never_promoted(self):
        report = self.decide({"sarimax": self.champion * 0.1})
        self.assertIsNone(report["promote"])
        self.assertIn("sarimax", report["challengers"])

    def test_rainfall_needs_wet_hours(self):
        report = self.decide({"lstm": self.champion * 0.1}, "precipitation_mm")
        self.assertIsNone(report["promote"])
        self.assertIn("wet hours", report["reason"])

    def test_calm_hours_do_not_count_against_direction_coverage(self):
        n = len(self.frames.targets)
        calm = np.arange(n) % 2 == 0
        self.frames.targets["target_wind_speed_ms"] = np.where(calm, 0.1, 5.0)
        champion = np.where(calm, np.nan, self.champion)
        report = promotion.decide(self.frames, "wind_direction_deg", champion,
                                  {"lstm": champion * 0.9}, self.mask)
        self.assertEqual(report["promote"], "lstm")
        self.assertEqual(report["rows"], report["rows_in_window"])

    def test_direction_error_wraps_and_skips_calm_hours(self):
        n = len(self.frames.targets)
        self.frames.targets["target_wind_direction_deg"] = 359.0
        self.frames.targets["target_wind_speed_ms"] = np.where(np.arange(n) % 2, 5.0, 0.1)
        north = {"wind_u_ms": np.zeros(n), "wind_v_ms": -np.ones(n)}  # from 0 degrees
        error = promotion.errors(self.frames, "wind_direction_deg", north, np.ones(n, bool))
        self.assertAlmostEqual(float(np.nanmax(error)), 1.0, places=4)
        self.assertEqual(int(np.isnan(error).sum()), (n + 1) // 2)


    def test_scores_need_no_champion_and_include_the_naive_baseline(self):
        frames, actual = self.frames, self.frames.targets["target_temperature_c"].to_numpy()
        mask = self.mask & (frames.horizon["issue_time"]
                            >= pd.Timestamp("2027-01-02", tz="UTC")).to_numpy()
        report = promotion.scores(frames, "temperature_c", {
            "lstm": {"temperature_c": actual + 1.0},
            "random_forest": {"temperature_c": actual}}, mask)
        self.assertEqual(report["rows"], int(mask.sum()))
        models = report["models"]
        self.assertEqual((models["lstm"]["mae"], models["lstm"]["rmse"]), (1.0, 1.0))
        self.assertEqual(models["random_forest"]["r2"], 1.0)
        # The baseline is the reference value 24 h before each target hour.
        when = frames.horizon["target_time"] - pd.Timedelta(days=1)
        naive = frames.reference["temperature_c"].reindex(when).to_numpy()
        self.assertAlmostEqual(models["naive_24h"]["mae"],
                               float(np.abs(naive - actual)[mask].mean()), places=3)

    def test_scores_of_direction_and_dry_weather_have_no_r2(self):
        n = len(self.frames.targets)
        zero = {name: np.zeros(n) for name in ("precipitation_mm", "wind_u_ms")}
        rain = promotion.scores(self.frames, "precipitation_mm", {"lstm": zero}, self.mask)
        wind = promotion.scores(self.frames, "wind_direction_deg",
                                {"lstm": {**zero, "wind_v_ms": -np.ones(n)}}, self.mask)
        self.assertIsNone(rain["models"]["lstm"]["r2"])
        self.assertIsNone(wind["models"]["lstm"]["r2"])
        self.assertLessEqual(wind["models"]["naive_24h"]["mae"], 180)


@unittest.skipIf(promotion is None, "training libraries not installed")
class ReplayTests(unittest.TestCase):
    setUp = DecisionTests.setUp

    def test_windows_stay_before_2026_and_do_not_overlap(self):
        spans = list(replay.windows("2025-10-01 00:00+00:00", "2026-01-01 00:00+00:00", promotion.RULE))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(spans, spans[1:])))
        self.assertLessEqual(spans[-1][1] + features.HOUR * 23,
                             pd.Timestamp("2026-01-01", tz="UTC"))

    def test_a_decision_is_judged_only_on_the_following_window(self):
        start = pd.Timestamp("2027-01-01", tz="UTC")
        rule = promotion.Rule(3, 2, 0.02, start)
        spans = [(start, start + rule.window), (start + rule.window, start + 2 * rule.window)]
        later = (self.frames.horizon["issue_time"] >= spans[1][0]).to_numpy()
        ones = np.ones(len(later))
        # Better in the first window, worse in the second.
        other = np.where(later, 2.0, 0.5)
        run = replay.replay(self.frames, "temperature_c",
                            {"random_forest": ones, "lstm": other}, spans,
                            "random_forest", rule)
        self.assertEqual((run["judged"], run["held"]), (1, 0))


@unittest.skipIf(promotion is None, "training libraries not installed")
class PublishTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.remote = FakeRegistry(self.tmp / "remote")
        self.champion = self.tmp / "champion"
        self.champion.mkdir()
        models = {}
        for name, family in inference.CHAMPIONS.items():
            entry = {"family": family, "cutoff": CHAMPION_CUTOFF, "last_label": CHAMPION_CUTOFF,
                     "file": f"{name}.bin"}
            (self.champion / entry["file"]).write_text("old", encoding="utf-8")
            entry["sha256"] = inference.digest(self.champion / entry["file"])
            if family == "lstm":
                entry["scaler_file"] = f"{name}.json"
                (self.champion / entry["scaler_file"]).write_text("{}", encoding="utf-8")
                entry["scaler_sha256"] = inference.digest(self.champion / entry["scaler_file"])
            models[name] = entry
        (self.champion / "manifest.json").write_text(json.dumps(
            {"version": "old", "cutoff": CHAMPION_CUTOFF, "train_start": "2024-01-22",
             "models": models}), encoding="utf-8")
        made = self.tmp / "candidates" / "random_forest"
        made.mkdir(parents=True)
        (made / "temperature_c.joblib").write_text("new", encoding="utf-8")
        self.entry = {"family": "random_forest", "cutoff": "2027-01-10 00:00:00+00:00",
                      "last_label": "2027-01-04", "file": "temperature_c.joblib",
                      "sha256": inference.digest(made / "temperature_c.joblib")}

    def bundle(self):
        return promotion.assemble(
            self.champion, self.tmp / "candidates", {"temperature_c": self.entry}, "new",
            {"temperature_c": {}}, self.tmp / "bundle")

    def test_only_the_promoted_model_changes(self):
        bundle = self.bundle()
        self.assertEqual((bundle / "temperature_c.joblib").read_text(encoding="utf-8"), "new")
        for name in ("uv_index.bin", "us_aqi.bin", "us_aqi.json"):
            self.assertEqual((bundle / name).read_bytes(), (self.champion / name).read_bytes())
        old = json.loads((self.champion / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(old["version"], "old")

    def publish(self, parity, previous=0):
        original = inference.Bundle.load
        inference.Bundle.load = classmethod(lambda cls, folder: None)  # not real models
        try:
            return promotion.publish(self.remote, self.bundle(), previous,
                                     self.tmp / "work", parity)
        finally:
            inference.Bundle.load = original

    def test_manifest_moves_only_after_the_download_is_verified(self):
        def broken(folder):
            raise promotion.PromotionError("differs")

        with self.assertRaises(promotion.PromotionError):
            self.publish(broken)
        self.assertEqual(self.remote.get_models(promotion.MANIFEST_NAME), [])

    def test_published_manifest_is_read_back_as_current(self):
        published = self.publish(lambda folder: None)
        self.assertEqual(published, {"bundle_version": 1, "manifest_version": 1})
        folder, number, pin = promotion.current(self.remote, {}, self.tmp / "next")
        self.assertEqual((number, pin["version"]), (1, 1))
        self.assertEqual((folder / "temperature_c.joblib").read_text(encoding="utf-8"), "new")

    def test_a_manifest_moved_by_another_run_is_not_overwritten(self):
        with self.assertRaisesRegex(promotion.PromotionError, "another run"):
            self.publish(lambda folder: None, previous=3)
        self.assertEqual(self.remote.get_models(promotion.MANIFEST_NAME), [])


@unittest.skipIf(promotion is None, "training libraries not installed")
class ConfigurationTests(unittest.TestCase):
    def test_tracked_configuration_covers_every_model(self):
        config = json.loads((ROOT / "config" / "training_config.json").read_text(encoding="utf-8"))
        for name in inference.CHAMPIONS:
            self.assertIn(name, config["forest_features"])
            self.assertIn(name, config["lstm_epochs"])
        self.assertEqual({m for models in promotion.TARGETS.values() for m in models},
                         set(inference.CHAMPIONS))
        self.assertNotIn(registry.SARIMAX_NAME, promotion.MANIFEST_NAME)
        self.assertNotIn("sarimax", promotion.PROMOTABLE)

    def test_promotion_is_opt_in(self):
        workflow = (ROOT / ".github" / "workflows" / "daily-training.yml").read_text(
            encoding="utf-8")
        self.assertIn('if [ "$PROMOTION" = "enabled" ] && [ "$DRY_RUN" != "true" ]; then args+=(--promote); fi', workflow)
        self.assertEqual(workflow.count("--promote"), 1)
        self.assertNotIn("AQICN", workflow)


if __name__ == "__main__":
    unittest.main()
