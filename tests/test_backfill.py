"""Offline backfill tests. All values are invented test data."""

import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import backfill_history  # noqa: E402
from src.config import Settings  # noqa: E402
from src.data import backfill as bf  # noqa: E402

WEATHER, AIR = bf.SOURCES
NOW = datetime(2024, 3, 6, 12, tzinfo=timezone.utc)


class FakeApi:
    """Returns every requested hour; nulls and failures are configurable."""

    def __init__(self, null_after=None, gaps=(), failures=()):
        self.null_after = null_after
        self.gaps = set(gaps)
        self.failures = list(failures)
        self.urls = []

    def __call__(self, url, headers, timeout):
        self.urls.append(url)
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            if failure is not None:
                status, body = failure
                return status, json.dumps(body).encode()
        query = parse_qs(urlsplit(url).query)
        source = WEATHER if "archive" in url else AIR
        day = date.fromisoformat(query["start_date"][0])
        times = []
        while day <= date.fromisoformat(query["end_date"][0]):
            times += [f"{day.isoformat()}T{h:02d}:00" for h in range(24)]
            day += timedelta(days=1)
        hourly = {"time": times}
        for variable in source.units:
            hourly[variable] = [
                None
                if (self.null_after and t > self.null_after) or (t, variable) in self.gaps
                else (0.5 if t.endswith("T05:00") else 0.0)
                for t in times
            ]
        payload = {
            "latitude": 25.0,
            "longitude": 67.0,
            "utc_offset_seconds": 0,
            "hourly_units": source.units,
            "hourly": hourly,
        }
        return 200, json.dumps(payload).encode()


class BackfillTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.sleeps = []

    def job(self, api, **kwargs):
        return bf.Backfill(
            Settings(), self.data, api, self.sleeps.append, kwargs.pop("now", NOW), **kwargs
        )

    def rows(self, source):
        path = self.data / "processed" / f"{source.name}_hourly.csv"
        with path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_month_chunks_cover_range_without_overlap(self):
        chunks = bf.month_chunks(date(2023, 12, 15), date(2024, 3, 2))
        self.assertEqual([c[0] for c in chunks], ["2023-12", "2024-01", "2024-02", "2024-03"])
        self.assertEqual(chunks[2][2], date(2024, 2, 29))
        for before, after in zip(chunks, chunks[1:]):
            self.assertEqual(after[1] - before[2], timedelta(days=1))

    def test_full_run_timestamps_rain_and_metadata(self):
        api = FakeApi()
        result = self.job(api).run_source(WEATHER, date(2024, 1, 1), date(2024, 12, 31))
        days = (date(2024, 3, 5) - date(2024, 1, 1)).days + 1  # capped at yesterday
        self.assertEqual(result["rows"], days * 24)
        self.assertEqual(result["latest_utc"], "2024-03-05T23:00Z")
        self.assertEqual(result["nonzero_rain_hours"], days)
        first = self.rows(WEATHER)[0]
        self.assertEqual(first["time_utc"], "2024-01-01T00:00:00Z")
        self.assertEqual(first["time_karachi"], "2024-01-01T05:00:00+05:00")
        self.assertEqual(first["data_type"], "reanalysis")
        meta = json.loads(
            (self.data / "processed" / "era5_weather_hourly.meta.json").read_text("utf-8")
        )
        self.assertEqual(meta["units"]["wind_speed_10m"], "m/s")
        self.assertIn("Copernicus", meta["attribution"])
        self.assertIn("models=era5", api.urls[0])
        self.assertIn("timezone=UTC", api.urls[0])

    def test_datasets_have_no_foreign_aqi_columns(self):
        job = self.job(FakeApi())
        job.run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
        columns = set(self.rows(AIR)[0])
        self.assertIn("us_aqi", columns)
        self.assertFalse({"aqi", "aqi_1to5", "openweather_aqi"} & columns)

    def test_second_run_uses_cache(self):
        api = FakeApi()
        self.job(api).run_source(AIR, date(2024, 1, 1), date(2024, 2, 29))
        calls = len(api.urls)
        second = self.job(api)
        second.run_source(AIR, date(2024, 1, 1), date(2024, 2, 29))
        self.assertEqual((len(api.urls), second.cache_hits), (calls, 2))

    def test_interrupted_run_resumes(self):
        bad = (400, {"error": True, "reason": "bad request"})
        api = FakeApi(failures=[None, bad])
        with self.assertRaises(bf.BackfillError):
            self.job(api).run_source(AIR, date(2024, 1, 1), date(2024, 2, 29))
        self.assertFalse((self.data / "processed").exists())
        second = self.job(api)
        second.run_source(AIR, date(2024, 1, 1), date(2024, 2, 29))
        self.assertEqual((second.cache_hits, second.requests), (1, 1))

    def test_corrupt_cache_is_downloaded_again(self):
        api = FakeApi()
        self.job(api).run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
        path = self.data / "raw" / "open_meteo" / AIR.name / "2024-01.json"
        path.write_text("{truncated", encoding="utf-8")
        second = self.job(api)
        second.run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
        self.assertEqual(second.requests, 1)

    def test_retries_server_errors_and_rate_limits(self):
        api = FakeApi(
            failures=[(503, {}), TimeoutError(), (429, {"reason": "Minutely limit"})]
        )
        job = self.job(api)
        job.run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
        self.assertEqual(job.requests, 4)
        self.assertEqual(self.sleeps[:3], [2, 8, 65])

    def test_daily_quota_and_client_errors_are_not_retried(self):
        for failure in ((429, {"reason": "Daily API limit exceeded"}), (400, {})):
            with self.subTest(failure=failure):
                job = self.job(FakeApi(failures=[failure]))
                with self.assertRaises(bf.BackfillError):
                    job.run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
                self.assertEqual(job.requests, 1)

    def test_retries_are_bounded(self):
        job = self.job(FakeApi(failures=[(500, {})] * 10))
        with self.assertRaises(bf.BackfillError):
            job.run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
        self.assertEqual(job.requests, 4)

    def test_internal_gaps_stay_empty_and_are_counted(self):
        api = FakeApi(gaps=[("2024-01-01T03:00", "us_aqi")])
        result = self.job(api).run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
        self.assertEqual(self.rows(AIR)[3]["us_aqi"], "")
        self.assertAlmostEqual(result["missing_percent"]["us_aqi"], 100 / 48, places=3)
        self.assertEqual(result["missing_percent"]["pm2_5"], 0)

    def test_publication_delay_is_trimmed_to_whole_days(self):
        api = FakeApi(null_after="2024-03-01T07:00")
        result = self.job(api).run_source(WEATHER, date(2024, 2, 27), date(2024, 3, 5))
        self.assertEqual(result["latest_utc"], "2024-02-29T23:00Z")
        self.assertEqual(result["days_not_yet_complete"], 5)

    def test_recent_month_with_gaps_is_requested_again(self):
        api = FakeApi(null_after="2024-03-01T23:00")
        self.job(api).run_source(WEATHER, date(2024, 3, 1), date(2024, 3, 5))
        second = self.job(api)
        second.run_source(WEATHER, date(2024, 3, 1), date(2024, 3, 5))
        self.assertEqual(second.requests, 1)

    def test_duplicates_are_removed_and_counted(self):
        def doubled(url, headers, timeout):
            status, body = FakeApi()(url, headers, timeout)
            payload = json.loads(body)
            for values in payload["hourly"].values():
                values.append(values[0])
            return status, json.dumps(payload).encode()

        result = self.job(doubled).run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))
        self.assertEqual((result["rows"], result["duplicates_removed"]), (48, 1))

    def test_bad_units_offset_or_dates_are_rejected(self):
        changes = {
            "unit": lambda p: p["hourly_units"].update(us_aqi="EAQI"),
            "offset": lambda p: p.update(utc_offset_seconds=18000),
            "date": lambda p: p["hourly"]["time"].__setitem__(0, "2030-01-01T00:00"),
        }
        for name, change in changes.items():
            def altered(url, headers, timeout, change=change):
                status, body = FakeApi()(url, headers, timeout)
                payload = json.loads(body)
                change(payload)
                return status, json.dumps(payload).encode()

            with self.subTest(name=name), self.assertRaises(bf.BackfillError):
                self.job(altered).run_source(AIR, date(2024, 1, 1), date(2024, 1, 2))

    def test_dry_run_sends_nothing(self):
        out = io.StringIO()
        with mock.patch.object(bf, "fetch_json", side_effect=AssertionError):
            with redirect_stdout(out):
                code = backfill_history.main(["--dry-run", "--data-dir", str(self.data)])
        self.assertEqual(code, 0)
        self.assertIn("weighted calls", out.getvalue())


if __name__ == "__main__":
    unittest.main()
