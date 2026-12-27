"""Structure of the GitHub Actions workflows. Skipped without PyYAML."""

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HAS_YAML = importlib.util.find_spec("yaml") is not None
EXPECTED = {
    "live-ingestion.yml": ("17 * * * *", "scripts/ingest_live.py",
                           {"OPENWEATHER_API_KEY", "AQICN_TOKEN",
                            "HOPSWORKS_API_KEY", "HOPSWORKS_PROJECT"}, 30),
    "daily-history.yml": ("43 3 * * *", "scripts/refresh_history.py",
                          {"HOPSWORKS_API_KEY", "HOPSWORKS_PROJECT"}, 45),
}


@unittest.skipUnless(HAS_YAML, "PyYAML not installed")
class WorkflowTests(unittest.TestCase):
    def test_workflows(self):
        import yaml

        for name, (cron, script, secrets, minutes) in EXPECTED.items():
            with self.subTest(name):
                text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
                data = yaml.safe_load(text)
                triggers = data[True]  # YAML 1.1 reads the key "on" as true
                self.assertEqual(triggers["schedule"], [{"cron": cron}])
                self.assertIn("workflow_dispatch", triggers)
                self.assertEqual(data["permissions"], {"contents": "read"})
                self.assertIn("group", data["concurrency"])
                self.assertIs(data["concurrency"]["cancel-in-progress"], False)
                (job,) = data["jobs"].values()
                self.assertEqual(job["runs-on"], "ubuntu-24.04")
                self.assertEqual(job["timeout-minutes"], minutes)  # covers job reruns
                run = job["steps"][-1]
                self.assertEqual(run["run"], f"python {script}")
                self.assertEqual(run["env"], {k: "${{ secrets.%s }}" % k for k in secrets})
                self.assertTrue((ROOT / script).is_file())
                for local_only in (".env", "CA_BUNDLE_FILE", "data/", "C:\\"):
                    self.assertNotIn(local_only, text)

    def test_agents_follow_ingestion_behind_a_switch(self):
        import yaml

        text = (ROOT / ".github" / "workflows" / "forecast.yml").read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        triggers = data[True]
        self.assertEqual(set(triggers), {"workflow_run", "workflow_dispatch"})  # no timer
        ingestion = yaml.safe_load((ROOT / ".github" / "workflows" / "live-ingestion.yml")
                                   .read_text(encoding="utf-8"))
        self.assertEqual(triggers["workflow_run"], {
            "workflows": [ingestion["name"]], "types": ["completed"], "branches": ["main"]})
        self.assertIs(triggers["workflow_dispatch"]["inputs"]["dry_run"]["default"], True)
        self.assertEqual(data["permissions"], {"contents": "read"})
        self.assertIs(data["concurrency"]["cancel-in-progress"], False)
        self.assertNotEqual(data["concurrency"]["group"], ingestion["concurrency"]["group"])
        job = data["jobs"]["agents"]
        self.assertIn("vars.SCHEDULED_FORECASTS == 'enabled'", job["if"])
        self.assertIn("workflow_run.conclusion == 'success'", job["if"])
        run = next(s for s in job["steps"] if s.get("id") == "agents")
        self.assertIn('[ "$ENABLED" = "enabled" ] && [ "$DRY_RUN" != "true" ]', run["run"])
        self.assertEqual({k for k in run["env"] if "HOPSWORKS" not in k}, {"ENABLED", "DRY_RUN"})
        self.assertEqual(job["steps"][-1]["if"].split(" && ")[0], "always()")

    def test_every_push_runs_the_whole_suite_without_secrets(self):
        import yaml

        text = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        self.assertTrue({"push", "pull_request"} <= set(data[True]))
        self.assertEqual(data["permissions"], {"contents": "read"})
        self.assertEqual(data["jobs"]["test"]["steps"][-1]["run"],
                         "python -m unittest discover -s tests")
        self.assertNotIn("secrets.", text)


if __name__ == "__main__":
    unittest.main()
