"""Live Hopsworks check, opt-in only. Read-only.

    $env:RUN_LIVE_TESTS = "1"; python -m unittest tests.test_live_hopsworks -v
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_settings  # noqa: E402
from src.feature_store import connection as hw  # noqa: E402


@unittest.skipUnless(os.environ.get("RUN_LIVE_TESTS") == "1", "RUN_LIVE_TESTS != 1")
class LiveHopsworksTests(unittest.TestCase):
    def test_project_feature_store_and_registry(self):
        checks = hw.diagnose(load_settings())
        if checks[0].status == "SKIPPED":
            self.skipTest(checks[0].detail)
        self.assertEqual([c for c in checks if c.status == "FAIL"], [])


if __name__ == "__main__":
    unittest.main()
