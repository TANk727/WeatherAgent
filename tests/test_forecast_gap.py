"""Offline tests for the forecast comparison. Values are invented test data."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.data import forecast_gap as fg  # noqa: E402
from src.data.openmeteo import LEAD_UNITS, OPEN_METEO, lead_name  # noqa: E402


def era5(**override):
    row = {
        "temperature_2m": 20.0,
        "relative_humidity_2m": 50.0,
        "precipitation": 0.0,
        "wind_speed_10m": 3.0,
        "wind_direction_10m": 350.0,
    }
    return {**row, **override}


class ForecastGapTests(unittest.TestCase):
    def test_lead_names_and_units(self):
        self.assertEqual(lead_name("precipitation", 0), "precipitation")
        self.assertEqual(lead_name("precipitation", 2), "precipitation_previous_day2")
        self.assertEqual(len(LEAD_UNITS), 20)
        self.assertEqual(LEAD_UNITS["wind_speed_10m_previous_day3"], "m/s")

    def test_supplementary_checks_are_unchanged(self):
        self.assertFalse(any(name.startswith("forecast_") for name in OPEN_METEO))

    def test_error_statistics(self):
        stats = fg.error_stats([(2.0, 1.0), (3.0, 4.0)])
        self.assertEqual((stats["bias"], stats["mae"], stats["rmse"]), (0.0, 1.0, 1.0))

    def test_direction_wraps_around_north(self):
        self.assertEqual(fg.direction_difference(10, 350), 20)
        self.assertEqual(fg.direction_difference(350, 10), -20)

    def test_rain_agreement(self):
        stats = fg.rain_stats([(1.0, 1.0), (0.0, 1.0), (1.0, 0.0), (0.0, 0.0)])
        self.assertEqual(stats["share_of_era5_wet_hours_forecast"], 0.5)
        self.assertEqual(stats["share_of_forecast_wet_hours_dry_in_era5"], 0.5)

    def test_compare_uses_the_lead_column_and_reports_missing(self):
        reference = {"2024-01-01T00:00:00Z": era5(), "2024-01-01T01:00:00Z": era5()}
        forecast = {
            "2024-01-01T00:00:00Z": {"temperature_2m": 99.0, "temperature_2m_previous_day1": 22.0},
            "2024-01-01T01:00:00Z": {"temperature_2m": 99.0, "temperature_2m_previous_day1": None},
        }
        stats = fg.compare(forecast, reference, 1)["temperature_2m"]
        self.assertEqual((stats["n"], stats["mae"], stats["coverage_percent"]), (1, 2.0, 50.0))

    def test_direction_ignored_when_calm(self):
        reference = {"2024-01-01T00:00:00Z": era5(wind_speed_10m=0.5)}
        forecast = {"2024-01-01T00:00:00Z": {"wind_direction_10m": 170.0}}
        self.assertEqual(fg.compare(forecast, reference, 0)["wind_direction_10m"]["n"], 0)


if __name__ == "__main__":
    unittest.main()
