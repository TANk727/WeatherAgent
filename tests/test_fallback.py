import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src.agents import fallback
from src.agents.store import Store
from src.config import Settings
from src.data.openmeteo import WEATHER_UNITS

NOW = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)


def row(provider="openweather_current", hour=11, fetched=NOW):
    at = datetime(2026, 12, 31, hour, tzinfo=timezone.utc)
    return {"provider": provider, "event_time": at, "available_at": fetched,
            "ingested_at": fetched}


class Readings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_each_reading_is_kept_once_and_aqicn_never(self):
        self.assertEqual(fallback.keep(self.folder, [row(), row("aqicn_station")], NOW), 1)
        later = NOW + timedelta(days=1)
        self.assertEqual(fallback.keep(self.folder, [row(fetched=later)], later), 0)
        self.assertEqual([r["available_at"] for r in fallback.waiting(self.folder)],
                         [NOW.isoformat()])

    def test_sync_moves_readings_aside_only_when_verified(self):
        fallback.keep(self.folder, [row()], NOW)
        hopsworks = mock.Mock()
        with mock.patch.object(fallback.live_store, "write",
                               return_value={"inserted": 0, "problems": ["not stored"]}):
            with self.assertRaises(RuntimeError):
                fallback.sync(self.folder, hopsworks, None)
        self.assertEqual(len(fallback.waiting(self.folder)), 1)
        with mock.patch.object(fallback.live_store, "write",
                               return_value={"inserted": 1, "problems": []}) as write:
            self.assertEqual(fallback.sync(self.folder, hopsworks, None), {"readings": 1})
        self.assertEqual(write.call_args.args[2][0]["event_time"], row()["event_time"])
        self.assertEqual(fallback.waiting(self.folder), [])
        self.assertFalse(fallback.anything_waiting(self.folder))

    def test_missed_hours_say_when_they_were_fetched(self):
        times = ["2026-12-31T09:00", "2026-12-31T10:00", "2026-12-31T11:00"]
        payload = {"latitude": 24.86, "longitude": 67.0, "hourly_units": dict(WEATHER_UNITS),
                   "hourly": {"time": times, **{n: [1.0] * 3 for n in WEATHER_UNITS}}}
        settings = Settings.__new__(Settings)
        object.__setattr__(settings, "city_lat", 24.86)
        object.__setattr__(settings, "city_lon", 67.0)
        since = datetime(2026, 12, 31, 10, tzinfo=timezone.utc)
        with mock.patch.object(fallback.Collector, "get", lambda self, url, params: payload), \
                mock.patch.object(fallback, "FORECAST_MODELS", ("gfs_seamless",)), \
                mock.patch.object(fallback.Collector, "openmeteo_air", side_effect=KeyError):
            rows = fallback.missed(settings, since, now=NOW)
        self.assertEqual(sorted(r["event_time"].hour for r in rows), [10, 11])
        self.assertEqual({r["available_at"] for r in rows}, {NOW})


class Publishing(unittest.TestCase):
    def test_earlier_history_stays_visible(self):
        previous = {"parts": {
            "runs": {"value": [{"issued": "2026-12-29T03:00:00+00:00"}]},
            "states": {"value": [{"event_time": "2026-12-29T03:00:00+00:00", "changes": [],
                                  "alerts": [], "report": None}]},
            "forecast": {"value": {"issued": "2026-12-29T03:00:00+00:00"}},
        }}
        store = Store()
        self.addCleanup(store.close)
        store.add_records("agent_state", [{
            "state_id": "a", "event_time": NOW.isoformat(),
            "state_json": json.dumps({"alerts": {}, "report": None, "run": {"changes": []}}),
        }], "state_id")
        parts = fallback.publishable(store, previous, NOW)["parts"]
        self.assertEqual(parts["forecast"]["value"]["issued"], "2026-12-29T03:00:00+00:00")
        self.assertEqual(parts["runs"]["value"], previous["parts"]["runs"]["value"])
        newest, older = parts["states"]["value"]
        self.assertIn("alerts", newest)
        self.assertEqual(sorted(older), ["changes", "event_time"])


if __name__ == "__main__":
    unittest.main()
