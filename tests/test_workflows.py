"""Structure of the GitHub Actions workflows. Skipped without PyYAML."""

import importlib.util
import os
import subprocess
import tempfile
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
        for needed in ("workflow_run.conclusion == 'success'",
                       "workflow_run.head_branch == 'main'",
                       "workflow_run.head_repository.full_name == github.repository"):
            self.assertIn("&& github.event." + needed, job["if"])
        # Only a timer or a dispatch may start it, never a pull request.
        self.assertEqual(job["if"].count("workflow_run.event == "), 2)
        self.assertNotIn("pull_request", job["if"])
        run = next(s for s in job["steps"] if s.get("id") == "agents")
        self.assertEqual({k: v for k, v in run["env"].items() if "secrets." not in v}, {
            "ENABLED": "${{ vars.SCHEDULED_FORECASTS }}", "DRY_RUN": "${{ inputs.dry_run }}",
            "REF": "${{ github.ref }}", "LLM": "${{ vars.AGENT_LLM }}",
            "DRIFT_TRAINING": "${{ vars.DRIFT_TRAINING }}",
            "GITHUB_TOKEN": "${{ vars.DRIFT_TRAINING == 'enabled' && github.token || '' }}"})
        self.assertEqual(job["permissions"], {"contents": "read", "actions": "write"})
        self.assertEqual({k for k, v in run["env"].items() if "secrets." in v},
                         {"HOPSWORKS_API_KEY", "HOPSWORKS_PROJECT", "GROQ_API_KEY"})
        keep = next(s for s in job["steps"] if s.get("name") == "Keep unsent rows")
        self.assertEqual(keep["if"].split(" && ")[0], "always()")

    def test_publishing_the_dashboard_is_separate_and_off_by_default(self):
        import yaml

        data = yaml.safe_load((ROOT / ".github" / "workflows" / "forecast.yml")
                              .read_text(encoding="utf-8"))
        agents, publish = data["jobs"]["agents"], data["jobs"]["publish"]
        steps = {s.get("id"): s for s in agents["steps"]}
        self.assertIn("vars.DASHBOARD_PUBLISH == 'enabled'", steps["snapshot"]["if"])
        self.assertIn("steps.agents.outputs.stored == 'true'", steps["snapshot"]["if"])
        for name in ("snapshot", "handover"):  # neither may fail the agents
            self.assertIs(steps[name]["continue-on-error"], True)
        self.assertEqual(agents["outputs"],
                         {"snapshot": "${{ steps.handover.outcome == 'success' }}"})
        # The job that can write to the repository runs no project code and
        # sees no secret; it can only replace its own branch.
        self.assertEqual(publish["permissions"], {"contents": "write"})
        self.assertIn("needs.agents.outputs.snapshot == 'true'", publish["if"])
        self.assertIn("github.ref == 'refs/heads/main'", publish["if"])
        self.assertNotIn("secrets.", str(publish))
        self.assertNotIn("checkout", str(publish))
        self.assertIn("dashboard-data:dashboard-data", publish["steps"][-1]["run"])
        self.assertNotIn("main", publish["steps"][-1]["run"])

    @unittest.skipUnless(os.name == "posix", "needs a POSIX shell")
    def test_agents_write_only_when_enabled_on_main_without_dry_run(self):
        import yaml

        data = yaml.safe_load((ROOT / ".github" / "workflows" / "forecast.yml")
                              .read_text(encoding="utf-8"))
        script = next(s for s in data["jobs"]["agents"]["steps"] if s.get("id") == "agents")["run"]
        main = "refs/heads/main"
        for enabled, dry, ref, writes in (
                ("enabled", "", main, True),  # after ingestion
                ("enabled", "false", main, True),  # by hand
                ("enabled", "true", main, False), ("", "", main, False),
                ("", "false", main, False), ("disabled", "false", main, False),
                ("enabled", "false", "refs/heads/other", False)):
            with self.subTest(enabled=enabled, dry=dry, ref=ref), \
                    tempfile.TemporaryDirectory() as folder:
                done = subprocess.run(
                    ["bash", "-e", "-c", 'python() { echo "ran: $*"; }\n' + script],
                    capture_output=True, text=True, check=True,
                    env={**os.environ, "ENABLED": enabled, "DRY_RUN": dry, "REF": ref, "LLM": "",
                         "DRIFT_TRAINING": "enabled",
                         "GITHUB_OUTPUT": str(Path(folder) / "out")})
                self.assertIn("ran: scripts/run_agents.py", done.stdout)
                self.assertEqual("--remote" in done.stdout, writes)
                self.assertEqual("--start-training" in done.stdout, writes)
                self.assertEqual((Path(folder) / "out").exists(), writes)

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
