"""Offline tests for recovery from failed materialization jobs."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.feature_store import jobs  # noqa: E402


class JobExecutionException(Exception):
    pass


class Group:
    """`outcomes`: the status of each job run, in order."""

    name = "g"

    def __init__(self, *outcomes, history=()):
        self.outcomes, self.inserts, self.reruns = list(outcomes), 0, 0
        self.runs = [SimpleNamespace(id=i, state="FINISHED", final_status=s)
                     for i, s in enumerate(history)]
        self.materialization_job = SimpleNamespace(
            get_executions=lambda: list(reversed(self.runs)), run=self.run)

    def _next(self):
        status = self.outcomes.pop(0)
        self.runs.append(SimpleNamespace(id=len(self.runs), state="FINISHED", final_status=status))
        if status != "SUCCEEDED":
            raise JobExecutionException("job failed")
        return self.runs[-1]

    def insert(self, frame, operation, wait, write_options):
        self.inserts += 1
        self._next()

    def run(self, await_termination):
        self.reruns += 1
        return self._next()


class JobTests(unittest.TestCase):
    def setUp(self):
        self.slept = []

    def test_failed_job_is_rerun_without_inserting_again(self):
        group = Group("FAILED", "SUCCEEDED")
        jobs.insert(group, "rows", {}, self.slept.append)
        self.assertEqual((group.inserts, group.reruns, self.slept), (1, 1, [60]))

    def test_reruns_are_bounded(self):
        group = Group("FAILED", "FAILED", "FAILED", "SUCCEEDED")
        with self.assertRaises(jobs.JobFailed):
            jobs.insert(group, "rows", {}, self.slept.append)
        self.assertEqual((group.inserts, group.reruns, self.slept), (1, 2, [60, 180]))

    def test_other_insert_errors_are_not_retried(self):
        group = Group()
        group.insert = lambda *a, **k: (_ for _ in ()).throw(ValueError("kafka"))
        with self.assertRaises(ValueError):
            jobs.insert(group, "rows", {}, self.slept.append)
        self.assertEqual((group.reruns, self.slept), (0, []))

    def test_recover_only_after_a_failed_run(self):
        healthy = Group(history=("FAILED", "SUCCEEDED"))
        jobs.recover(healthy, True, self.slept.append)
        broken = Group("SUCCEEDED", history=("SUCCEEDED", "FAILED"))
        jobs.recover(broken, True, self.slept.append)
        jobs.recover(Group(), False, self.slept.append)
        self.assertEqual((healthy.reruns, broken.reruns, broken.inserts), (0, 1, 0))


if __name__ == "__main__":
    unittest.main()
