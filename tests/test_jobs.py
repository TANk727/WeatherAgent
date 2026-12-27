"""Offline tests for recovery from failed materialization jobs."""

import importlib.util
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.data import live  # noqa: E402
from src.feature_store import ingestion as ing  # noqa: E402
from src.feature_store import jobs, live_store  # noqa: E402
from tests.test_live_ingestion import NOW, FakeGroup, collect, store_for  # noqa: E402

HAS_PANDAS = importlib.util.find_spec("pandas") is not None


class JobExecutionException(Exception):
    pass


def execution(order, status, number=None):
    """`order` sets the submission time; `number` is the unrelated id."""
    return SimpleNamespace(id=order if number is None else number, state="FINISHED",
                           final_status=status,
                           submission_time=f"2026-12-27T{order:02}:00:00.000Z")


class Group:
    """`outcomes`: the status of each job run, in order."""

    name = "g"

    def __init__(self, *outcomes, history=()):
        self.outcomes, self.inserts, self.reruns = list(outcomes), 0, 0
        self.runs = [execution(i, s) for i, s in enumerate(history)]
        self.materialization_job = SimpleNamespace(
            get_executions=lambda: list(reversed(self.runs)), run=self.run)

    def _next(self):
        status = self.outcomes.pop(0)
        self.runs.append(execution(len(self.runs), status))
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

    def test_no_rerun_when_every_key_is_stored(self):
        group = Group("FAILED")
        jobs.insert(group, "rows", {}, self.slept.append, present=lambda: True)
        self.assertEqual((group.inserts, group.reruns), (1, 0))

    def test_failed_key_check_still_reruns_without_inserting(self):
        group = Group("FAILED", "SUCCEEDED")

        def broken():
            raise TimeoutError("SECRET")

        out = io.StringIO()
        with redirect_stdout(out):
            jobs.insert(group, "rows", {}, self.slept.append, present=broken)
        self.assertEqual((group.inserts, group.reruns), (1, 1))
        self.assertIn("recovered on rerun 1", out.getvalue())
        self.assertNotIn("SECRET", out.getvalue())

    def test_latest_job_is_chosen_by_time_not_by_id(self):
        # As seen on 27 December 2026: the newest job had the lower id.
        broken = Group("SUCCEEDED")
        broken.runs = [execution(1, "SUCCEEDED", 354531), execution(2, "FAILED", 354082)]
        jobs.recover(broken, True, self.slept.append)
        self.assertEqual(broken.reruns, 1)
        healthy = Group()
        healthy.runs = [execution(1, "FAILED", 354531), execution(2, "SUCCEEDED", 354082)]
        jobs.recover(healthy, True, self.slept.append)
        self.assertEqual(healthy.reruns, 0)

    def test_success_without_the_rows_is_not_a_recovery(self):
        group = Group("FAILED", "SUCCEEDED")
        original = group.insert

        def insert(*args, **options):
            try:
                original(*args, **options)
            finally:  # another run's job finished later, without these rows
                group.runs.append(execution(len(group.runs), "SUCCEEDED"))

        group.insert = insert
        jobs.insert(group, "rows", {}, self.slept.append, present=lambda: False)
        self.assertEqual(group.reruns, 1)

    def test_killed_jobs_are_recovered(self):
        group = Group("SUCCEEDED", history=("KILLED",))
        jobs.recover(group, True, self.slept.append)
        self.assertEqual(group.reruns, 1)

    def test_never_starts_beside_a_running_execution(self):
        group = Group(history=("FAILED",))
        group.runs[0].state = "RUNNING"
        with self.assertRaises(ing.IngestionError):
            jobs.recover(group, True, self.slept.append)
        self.assertEqual(group.reruns, 0)


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class LiveRecoveryTests(unittest.TestCase):
    """live_modelled_conditions: rows stay queued while the job fails."""

    def setUp(self):
        group = FakeGroup(live.GROUP)
        self.queue, self.inserts, self.fail = [], 0, 0

        def materialize():
            status = "FAILED" if self.fail else "SUCCEEDED"
            self.fail = max(0, self.fail - 1)
            group.jobs.append(execution(len(group.jobs), status))
            if status == "FAILED":
                raise JobExecutionException("HoodieUpsertException")
            for rows in self.queue:
                for row in rows:
                    group.table[(row["city"], row["provider"], row["event_time"])] = row
            self.queue.clear()
            return group.jobs[-1]

        def insert(frame, operation, wait, write_options):
            self.inserts += 1
            self.queue.append(frame.to_dict("records"))
            materialize()

        group.insert = insert
        group.materialization_job.run = lambda await_termination: materialize()
        self.group = group
        self.rows = [r.row for r in collect()[0].values() if r.row]

    def write(self):
        with redirect_stdout(io.StringIO()):
            return live_store.write(store_for(self.group), SimpleNamespace, self.rows,
                                    sleep=lambda _: None)

    def test_one_failure_is_recovered_and_verified(self):
        self.fail = 1
        result = self.write()
        self.assertEqual((self.inserts, result["inserted"], result["problems"]), (1, 6, []))
        self.assertEqual(len(self.group.table), 6)

    def test_exhausted_retries_fail_then_the_next_run_does_not_reinsert(self):
        self.fail = 3
        # An empty store lists no group yet, as on a first write; give it one.
        self.group.table[("karachi", "old", NOW)] = {
            **self.rows[0], "provider": "old", "event_time": NOW}
        with self.assertRaises(jobs.JobFailed):
            self.write()
        result = self.write()
        self.assertEqual((self.inserts, result["inserted"], result["already_stored"]), (1, 0, 6))

    def test_exhausted_history_refresh_exits_with_failure(self):
        from scripts import refresh_history

        project = SimpleNamespace(get_feature_store=lambda: None)
        hsfs = {"hsfs": SimpleNamespace(), "hsfs.feature": SimpleNamespace(Feature=None)}
        out = io.StringIO()
        with mock.patch.dict(sys.modules, hsfs), \
             mock.patch.object(refresh_history, "load_settings",
                               return_value=SimpleNamespace(secrets=lambda: [])), \
             mock.patch.object(refresh_history.connection, "require_configuration"), \
             mock.patch.object(refresh_history.connection, "connect", return_value=project), \
             mock.patch.object(refresh_history.refresh, "refresh",
                               side_effect=jobs.JobFailed("still failing")), \
             redirect_stdout(out):
            self.assertEqual(refresh_history.main([]), 1)
        self.assertIn("FAIL: JobFailed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
