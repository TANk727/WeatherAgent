"""Offline tests for validation, splits, lead availability and EDA helpers."""

import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.data import splits, validation  # noqa: E402
from src.eda import stats, svg  # noqa: E402


def row(stamp, local, **values):
    return {
        "time_utc": stamp, "time_karachi": local, "temperature_2m": "20",
        "precipitation": "0", "us_aqi": "50", **values,
        "source": "era5_weather", "data_type": "reanalysis",
    }


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


class ValidationTests(unittest.TestCase):
    def test_clean_rows(self):
        report = validation.check_rows(
            [row("2024-01-01T00:00:00Z", "2024-01-01T05:00:00+05:00"),
             row("2024-01-01T01:00:00Z", "2024-01-01T06:00:00+05:00")]
        )
        for key in ("duplicate_timestamps", "missing_hours", "karachi_time_mismatches"):
            self.assertEqual(report[key], 0)

    def test_detects_gap_duplicate_and_wrong_local_time(self):
        first = row("2024-01-01T00:00:00Z", "2024-01-01T00:00:00+00:00")
        later = row("2024-01-01T03:00:00Z", "2024-01-01T08:00:00+05:00")
        report = validation.check_rows([first, later, later])
        self.assertEqual(report["missing_hours"], 2)
        self.assertEqual(report["duplicate_timestamps"], 1)
        self.assertEqual(report["karachi_time_mismatches"], 1)

    def test_missing_zero_and_invalid_are_distinct(self):
        report = validation.check_rows(
            [row("2024-01-01T00:00:00Z", "2024-01-01T05:00:00+05:00", us_aqi="", precipitation="-1"),
             row("2024-01-01T01:00:00Z", "2024-01-01T06:00:00+05:00", us_aqi="0")]
        )["variables"]
        self.assertEqual((report["us_aqi"]["missing"], report["us_aqi"]["suspicious_zeros"]), (1, 1))
        self.assertEqual(report["precipitation"]["out_of_range"], 1)
        self.assertEqual((report["precipitation"]["zeros"], report["precipitation"]["suspicious_zeros"]), (1, 0))


class SplitTests(unittest.TestCase):
    def test_folds_are_chronological_and_never_reach_the_test_period(self):
        previous_end = None
        for _, start, end in splits.VALIDATION_FOLDS:
            (train_start, train_end), _ = splits.fold_ranges(start, end)
            self.assertLess(train_start, train_end)
            self.assertGreaterEqual(start - train_end, timedelta(hours=72))
            self.assertLessEqual(end, splits.TEST_START)
            if previous_end:
                self.assertEqual(start, previous_end)
            previous_end = end
        self.assertEqual(previous_end, splits.TEST_START)

    def test_development_excludes_test_hours(self):
        self.assertTrue(splits.is_development(at("2025-12-31T23:00")))
        self.assertFalse(splits.is_development(at("2026-01-01T00:00")))

    def test_run_behind_previous_day(self):
        run = splits.previous_day_run(at("2026-09-10T11:00"), 1)
        self.assertEqual(run, at("2026-09-09T06:00"))  # lead 29 h
        self.assertEqual(splits.previous_day_run(at("2026-09-10T00:00"), 2), at("2026-09-08T00:00"))

    def test_no_lead_day_is_ever_used_before_publication(self):
        start = at("2025-03-01T00:00")
        for offset in range(24):
            issued = start + timedelta(hours=offset)
            for horizon in range(1, 73):
                day = splits.usable_lead_day(issued, horizon)
                run = splits.previous_day_run(issued + timedelta(hours=horizon), day)
                self.assertLessEqual(run + timedelta(hours=7), issued)

    def test_day_one_does_not_cover_the_whole_first_day(self):
        issued = at("2025-03-01T00:00")
        self.assertEqual(splits.usable_lead_day(issued, 1), 1)
        self.assertEqual(splits.usable_lead_day(issued, 17), 1)
        self.assertEqual(splits.usable_lead_day(issued, 19), 2)  # run not yet published
        self.assertEqual(splits.usable_lead_day(issued, 24), 2)
        self.assertFalse(splits.is_available(issued, issued, 0))


class StatsTests(unittest.TestCase):
    def test_describe_flags_but_keeps_outliers(self):
        result = stats.describe([1, 2, 3, 4, 100])
        self.assertEqual((result["n"], result["max"], result["iqr_outliers"]), (5, 100, 1))
        self.assertEqual(result["median"], 3)

    def test_circular_mean_wraps_north(self):
        result = stats.circular_summary([350, 10])
        self.assertLess(min(result["mean_direction"], 360 - result["mean_direction"]), 1e-6)
        self.assertGreater(result["resultant_length"], 0.98)

    def test_sectors_and_components(self):
        self.assertEqual(stats.sector_frequencies([359, 1, 90, 90], 4), [0.5, 0.5, 0.0, 0.0])
        u, v = stats.wind_components(10, 270)  # westerly blows towards the east
        self.assertAlmostEqual(u, 10)
        self.assertAlmostEqual(v, 0)

    def test_autocorrelation_of_periodic_series(self):
        wave = [0, 1, 0, -1] * 25
        self.assertAlmostEqual(stats.autocorrelation(wave, 4), 1.0)


class ChartTests(unittest.TestCase):
    def test_charts_are_well_formed_xml(self):
        charts = [
            svg.small_multiples("t<&", "n", [dict(title="a", labels=["x", "y"], values=[1, 2])]),
            svg.small_multiples("t", "n", [dict(title="a", labels=["x"], values=[0], kind="bar")]),
            svg.heatmap("t", "n", ["a", "b"], [[1, -0.5], [-0.5, 1]]),
            svg.wind_rose("t", "n", [("s", [0.5, 0.5, 0, 0])]),
        ]
        for chart in charts:
            ET.fromstring(chart)


PROCESSED = ROOT / "data" / "processed"


@unittest.skipUnless((PROCESSED / "era5_weather_hourly.csv").is_file(), "no local datasets")
class LocalDatasetTests(unittest.TestCase):
    def test_reference_datasets_are_intact(self):
        for name in ("era5_weather", "cams_air_quality"):
            with self.subTest(name=name):
                report = validation.validate_dataset(PROCESSED / f"{name}_hourly.csv")
                for key in ("duplicate_timestamps", "missing_hours", "karachi_time_mismatches"):
                    self.assertEqual(report[key], 0)
                self.assertTrue(report["units_cover_columns"])
                self.assertEqual(sum(v["out_of_range"] for v in report["variables"].values()), 0)


if __name__ == "__main__":
    unittest.main()
