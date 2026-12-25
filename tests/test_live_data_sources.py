"""Live integration tests: real requests, opt-in only.

    $env:RUN_LIVE_TESTS = "1"; python -m unittest tests.test_live_data_sources -v

One Call is never called here.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.check_data_sources import Checker  # noqa: E402
from src.config import load_settings  # noqa: E402


@unittest.skipUnless(os.environ.get("RUN_LIVE_TESTS") == "1", "RUN_LIVE_TESTS != 1")
class LiveTests(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings()
        self.checker = Checker(self.settings)

    def test_openweather_current(self):
        if not self.settings.openweather_api_key:
            self.skipTest("OPENWEATHER_API_KEY not set")
        self.assertEqual(self.checker.current_weather().status, "OK")

    def test_openweather_pollution_history(self):
        if not self.settings.openweather_api_key:
            self.skipTest("OPENWEATHER_API_KEY not set")
        self.assertEqual(self.checker.pollution_history(30).status, "OK")

    def test_aqicn_live(self):
        if not self.settings.aqicn_token:
            self.skipTest("AQICN_TOKEN not set")
        # NO_DATA (stale or distant station) is a valid provider answer.
        self.assertIn(self.checker.aqicn_live().status, {"OK", "NO_DATA"})


if __name__ == "__main__":
    unittest.main()
