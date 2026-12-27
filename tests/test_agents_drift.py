"""Drift monitoring: evidence requirements, publication delays, advice."""

import unittest

import numpy as np
import pandas as pd

from src.agents import drift, forecast, runtime
from src.agents.store import Store
from tests.test_agents_forecast import NOW, ORIGIN, FakeBundle

CONFIG = drift.load(drift.CONFIG)
RNG = np.random.default_rng(0)
HOURS = pd.date_range("2024-01-01", "2025-12-31 23:00", freq="h", tz="UTC")
SERIES = {name: pd.Series(RNG.normal(20, 3, len(HOURS)), index=HOURS)
          for name in (*CONFIG["inputs"], *CONFIG["predictions"])}
REFERENCE = drift.build_reference(SERIES, CONFIG)


def inputs(shift=0.0, hours=360):
    index = pd.date_range(end=NOW.floor("h"), periods=hours, freq="h")
    return pd.DataFrame({n: RNG.normal(20 + shift, 3, hours) for n in CONFIG["inputs"]}, index=index)


def status(checks):
    return {c["check"]: c["status"] for c in checks}


def stored_forecasts(days=8, error=0.0):
    """Hourly runs; temperature truth is 20, forecasts are 20 + error."""
    store = Store()
    for i in range(days * 24):
        moment = NOW - pd.Timedelta(days=days + 8) + pd.Timedelta(hours=i)
        bundle = FakeBundle({"temperature_c": 20.0 + error})
        store.add_forecasts([r for r in forecast.run(
            lambda: (bundle, ORIGIN), lambda: (None, None), now=moment)["rows"]
            if r["metric"] == "temperature_c" and r["horizon_h"] == 1])
    return store


def actuals():
    index = pd.date_range(end=NOW.floor("h"), periods=30 * 24, freq="h")
    frame = pd.DataFrame({"temperature_c": 20.0}, index=index)
    return runtime._actuals([(frame, index + pd.Timedelta(days=6))])


class DriftTests(unittest.TestCase):
    def test_reference_uses_no_2026_rows(self):
        later = {n: pd.concat([s, pd.Series(1000.0, index=HOURS + pd.DateOffset(years=2))])
                 for n, s in SERIES.items()}
        self.assertEqual(drift.build_reference(later, CONFIG), REFERENCE)

    def test_input_drift_and_missingness(self):
        same = status(drift.input_checks(inputs(), REFERENCE, CONFIG, NOW))
        self.assertEqual(set(same.values()), {"ok"})
        moved = status(drift.input_checks(inputs(shift=15), REFERENCE, CONFIG, NOW))
        self.assertEqual(moved["input:us_aqi"], "breach")
        short = status(drift.input_checks(inputs(hours=48), REFERENCE, CONFIG, NOW))
        self.assertEqual(short["input:us_aqi"], "insufficient_evidence")
        self.assertEqual(short["missing:us_aqi"], "breach")
        none = status(drift.input_checks(None, REFERENCE, CONFIG, NOW))
        self.assertEqual(set(none.values()), {"insufficient_evidence"})

    def test_labels_count_only_after_publication(self):
        store = stored_forecasts(days=8)
        rows = store.ledger()
        early = drift.score(rows, actuals(), NOW - pd.Timedelta(days=12), "test")
        self.assertTrue(all(pd.Timestamp(r["target_time"]) <= NOW - pd.Timedelta(days=18)
                            for r in early))
        self.assertLess(len(early), len(drift.score(rows, actuals(), NOW, "test")))

    def test_performance_breach_recommends_but_does_not_act(self):
        result = drift.monitor(stored_forecasts(error=5.0), inputs(), REFERENCE, CONFIG, NOW,
                               actuals(), "test")
        self.assertEqual(result["reasons"], ["performance:temperature_c"])
        few = drift.monitor(stored_forecasts(days=2, error=5.0), inputs(), REFERENCE, CONFIG,
                            NOW, actuals(), "test")
        self.assertEqual(status(few["checks"])["performance:temperature_c"],
                         "insufficient_evidence")
        self.assertFalse(few["retrain_recommended"])

    def test_input_drift_must_persist(self):
        store = Store()
        first = drift.monitor(store, inputs(shift=15), REFERENCE, CONFIG, NOW)
        self.assertFalse(first["retrain_recommended"])
        again = drift.monitor(store, inputs(shift=15), REFERENCE, CONFIG, NOW)
        self.assertFalse(again["retrain_recommended"])  # the same window twice
        second = drift.monitor(store, inputs(shift=15), REFERENCE, CONFIG,
                               NOW + pd.Timedelta(hours=24))
        self.assertIn("input:us_aqi", second["reasons"])
        self.assertEqual(len({h["window_end"] for h in store.drift_history()}), 2)


if __name__ == "__main__":
    unittest.main()
