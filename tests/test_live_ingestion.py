"""Offline tests for live ingestion and the daily refresh. No network."""

import importlib.util
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import ingest_live, refresh_history  # noqa: E402
from src.config import Settings  # noqa: E402
from src.data import live  # noqa: E402
from src.data.openmeteo import AIR_UNITS, WEATHER_UNITS  # noqa: E402
from src.feature_store import ingestion as ing  # noqa: E402
from src.feature_store import live_store, refresh  # noqa: E402

NOW = datetime(2026, 12, 25, 10, 17, tzinfo=timezone.utc)
HAS_PANDAS = importlib.util.find_spec("pandas") is not None
SETTINGS = Settings(openweather_api_key="FAKE-owm-key", aqicn_token="FAKE-aqicn",
                    hopsworks_api_key="FAKE-hw", hopsworks_project="demo")
CITY = {"lat": 24.86, "lon": 67.0}


class Providers:
    """Answers like the four APIs. `down` lists hosts that fail."""

    def __init__(self, age=timedelta(minutes=10), down=(), coord=CITY, rain=None):
        self.when, self.down, self.coord, self.rain = NOW - age, down, coord, rain
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append(url)
        if any(host in url for host in self.down):
            return 503, b'{"message": "unavailable"}'
        stamp = int(self.when.timestamp())
        if "/data/2.5/weather" in url:
            body = {"coord": self.coord, "dt": stamp, "main": {"temp": 21.5, "humidity": 40},
                    "wind": {"speed": 3.1, "deg": 40}}
            if self.rain is not None:
                body["rain"] = {"1h": self.rain}
        elif "air_pollution" in url:
            body = {"coord": self.coord, "list": [{"dt": stamp, "main": {"aqi": 3}, "components": {
                "pm2_5": 30, "pm10": 60, "no2": 10, "so2": 5, "co": 300, "o3": 0}}]}
        elif "waqi.info" in url:
            body = {"status": "ok", "data": {"aqi": 987, "city": {"geo": [self.coord["lat"], self.coord["lon"]]},
                    "time": {"iso": self.when.isoformat()}}}
        else:
            units = AIR_UNITS if "air-quality" in url else WEATHER_UNITS
            hour = self.when.replace(minute=0)
            times = [(hour + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in (-1, 0, 1)]
            body = {"latitude": self.coord["lat"], "longitude": self.coord["lon"],
                    "hourly_units": units,
                    "hourly": {"time": times, **{n: [1.0, 2.0, 3.0] for n in units}}}
        return 200, json.dumps(body).encode()


def collect(settings=SETTINGS, **kwargs):
    providers = Providers(**kwargs)
    readings = live.Collector(settings, now=NOW, transport=providers,
                              sleep=lambda _: None).collect()
    return {r.provider: r for r in readings}, providers


class CollectorTests(unittest.TestCase):
    def test_rows_keep_identity_time_and_type(self):
        readings, _ = collect()
        rows = [r.row for r in readings.values() if r.row]
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertEqual(set(row), set(live.GROUP.schema))
            self.assertEqual(row["source"], row["provider"])
            self.assertEqual((row["data_type"], row["available_at"], row["available_at_estimated"]),
                             ("modelled", NOW, False))
            self.assertLessEqual(row["event_time"], NOW)
        owm = readings["openweather_air_pollution"].row
        self.assertEqual((owm["openweather_aqi_1to5"], owm["us_aqi"], owm["o3_ugm3"]), (3, None, 0.0))

    def test_unreported_rain_is_empty_not_zero(self):
        self.assertIsNone(collect()[0]["openweather_current"].row["precipitation_mm"])
        self.assertEqual(collect(rain=1.5)[0]["openweather_current"].row["precipitation_mm"], 1.5)

    def test_aqicn_is_never_a_row_or_printed(self):
        reading = collect()[0]["aqicn_station"]
        self.assertEqual((reading.status, reading.row), ("ok", None))
        self.assertNotIn("987", reading.detail)

    def test_stale_and_distant_readings_are_rejected(self):
        readings, _ = collect(age=timedelta(hours=8))
        self.assertEqual({r.status for r in readings.values()}, {"stale"})
        readings, _ = collect(coord={"lat": 31.5, "lon": 74.3})
        self.assertEqual({r.status for r in readings.values()}, {"outside_area"})

    def test_one_provider_down_does_not_stop_the_others(self):
        readings, providers = collect(down=("openweathermap.org",))
        self.assertEqual(readings["openweather_current"].status, "unavailable")
        self.assertEqual(sum(1 for r in readings.values() if r.row), 4)
        self.assertEqual(sum("/data/2.5/weather" in c for c in providers.calls), 3)  # retried

    def test_missing_keys_are_not_requested(self):
        readings, providers = collect(Settings())
        self.assertEqual(readings["openweather_current"].status, "not_configured")
        self.assertEqual(readings["aqicn_station"].status, "not_configured")
        self.assertFalse(any("openweathermap" in c or "waqi" in c for c in providers.calls))


class Records:
    def __init__(self, rows):
        self.rows = rows

    def to_dict(self, _):
        return [dict(r) for r in self.rows]


class FakeFeature:
    def __init__(self, name):
        self.name = name

    def __ge__(self, value):
        return self.name, value


class FakeGroup:
    def __init__(self, spec, rows=()):
        self.spec, self.name, self.version = spec, spec.name, 1
        self.online_enabled, self.primary_key = False, list(spec.primary_key)
        self.features = [SimpleNamespace(name=n, type=t) for n, t in spec.schema.items()]
        self.table, self.jobs, self.batches = {}, [], []
        self.full_reads, self.filters = 0, []
        self.materialization_job = SimpleNamespace(get_executions=lambda: self.jobs)
        if rows:
            self._store(rows)

    def _store(self, rows):
        for row in rows:
            self.table[tuple(row[k] for k in dict.fromkeys((*self.primary_key, "event_time")))] = dict(row)
        self.jobs.append(SimpleNamespace(
            state="FINISHED", final_status="SUCCEEDED",
            submission_time="2026-12-27T00:00:00.000Z"))

    def insert(self, frame, operation, wait, write_options):
        assert write_options["kafka_producer_config"]["ssl.endpoint.identification.algorithm"] == "https"
        rows = frame.to_dict("records")
        self.batches.append(len(rows))
        self._store(rows)

    def read(self):
        self.full_reads += 1
        return Records(self.table.values())

    def get_feature(self, name):
        return FakeFeature(name)

    def filter(self, condition):
        name, since = condition
        self.filters.append(condition)
        return SimpleNamespace(
            read=lambda: Records([r for r in self.table.values() if r[name] >= since]))


def store_for(group):
    return SimpleNamespace(get_feature_groups=lambda: [group] if group.table else [],
                           get_feature_group=lambda name, version: group,
                           create_feature_group=lambda **kwargs: group)


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class LiveStoreTests(unittest.TestCase):
    def rows(self):
        return [r.row for r in collect()[0].values() if r.row]

    def test_second_run_inserts_nothing_and_keeps_first_availability(self):
        group = FakeGroup(live.GROUP)
        first = live_store.write(store_for(group), SimpleNamespace, self.rows(), sleep=lambda _: None)
        self.assertEqual((first["inserted"], first["problems"]), (6, []))
        later = [{**r, "available_at": NOW + timedelta(hours=1)} for r in self.rows()]
        second = live_store.write(store_for(group), SimpleNamespace, later, sleep=lambda _: None)
        self.assertEqual((second["inserted"], second["already_stored"], group.batches), (0, 6, [6]))
        self.assertEqual({r["available_at"] for r in group.table.values()}, {NOW})

    def test_frame_types(self):
        frame = live_store.to_frame(self.rows())
        self.assertEqual(str(frame["openweather_aqi_1to5"].dtype), "Int32")
        self.assertEqual(str(frame["us_aqi"].dtype), "float64")


def reference(dataset, hours, change=None):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(hours):
        when = start + timedelta(hours=i)
        rows.append({"city": "karachi", **{c: 1.0 for c in dataset.measures.values()},
                     "event_time": when, "available_at": when + dataset.delay,
                     "available_at_estimated": True, "source": "x",
                     "data_type": dataset.data_type, "ingested_at": NOW})
    for index, column, value in change or []:
        rows[index][column] = value
    return rows


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class RefreshTests(unittest.TestCase):
    data = ing.AIR_QUALITY

    def run_refresh(self, group, fetched, **kwargs):
        calls = []

        def fetch(dataset, settings, start, now):
            calls.append(start)
            return fetched

        result = refresh.refresh(self.data, store_for(group), SimpleNamespace, SETTINGS,
                                 now=NOW, fetch=fetch, sleep=lambda _: None, **kwargs)
        return result, calls

    def test_appends_new_hours_and_reports_revisions_without_overwriting(self):
        group = FakeGroup(self.data.spec, reference(self.data, 240))
        fetched = reference(self.data, 264, change=[(230, "us_aqi", 9.0)])[72:]
        result, calls = self.run_refresh(group, fetched)
        self.assertEqual((result["new_rows"], result["revised_hours"], result["written"]), (24, 1, True))
        self.assertEqual(result["largest_change"], {"us_aqi": 8.0})
        self.assertEqual(group.batches, [24])
        self.assertEqual(sorted(group.table.values(), key=lambda r: r["event_time"])[230]["us_aqi"], 1.0)
        self.assertEqual(calls, [date(2026, 12, 3)])  # a week before the latest stored hour
        again, _ = self.run_refresh(group, fetched)
        self.assertEqual((again["new_rows"], group.batches), (0, [24]))

    def test_dry_run_and_empty_history_write_nothing(self):
        group = FakeGroup(self.data.spec, reference(self.data, 24))
        result, _ = self.run_refresh(group, reference(self.data, 48), write=False)
        self.assertEqual((result["new_rows"], result["written"], group.batches), (24, False, []))
        with self.assertRaises(ing.IngestionError):
            self.run_refresh(FakeGroup(self.data.spec), [])

    def test_full_upload_still_works_after_rows_were_appended(self):
        group = FakeGroup(self.data.spec, reference(self.data, 72))
        result = ing.ingest(self.data, store_for(group), SimpleNamespace, reference(self.data, 48),
                            sleep=lambda _: None, log=lambda _: None)
        self.assertEqual((result["inserts"], len(result["remote"])), (0, 48))


class ScriptTests(unittest.TestCase):
    def run_main(self, module, settings, argv, **patches):
        out = io.StringIO()
        with mock.patch.object(module, "load_settings", return_value=settings), \
             redirect_stdout(out):
            for name, value in patches.items():
                patcher = mock.patch.object(module.connection, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)
            code = module.main(argv)
        return code, out.getvalue()

    def test_missing_hopsworks_credentials_exit_2(self):
        for module in (ingest_live, refresh_history):
            code, output = self.run_main(module, Settings(), [])
            self.assertEqual(code, 2)
            self.assertIn("HOPSWORKS_API_KEY", output)

    def test_all_providers_down_exits_1_without_writing(self):
        readings = [live.Reading("openweather_current", "unavailable", "timeout")]
        connect = mock.Mock(side_effect=RuntimeError("down"))
        with mock.patch.object(ingest_live.Collector, "collect", return_value=readings), \
             mock.patch.object(ingest_live.live_store, "write") as write:
            code, _ = self.run_main(ingest_live, SETTINGS, [], connect=connect)
        self.assertEqual(code, 1)
        write.assert_not_called()

    def test_hopsworks_failure_exits_1_without_leaking(self):
        readings = [live.Reading("p", "ok", "read", {"provider": "p"})]
        with mock.patch.object(ingest_live.Collector, "collect", return_value=readings):
            code, output = self.run_main(
                ingest_live, SETTINGS, [],
                connect=mock.Mock(side_effect=RuntimeError("bad FAKE-hw")))
        self.assertEqual(code, 1)
        self.assertNotIn("FAKE-hw", output)


if __name__ == "__main__":
    unittest.main()
