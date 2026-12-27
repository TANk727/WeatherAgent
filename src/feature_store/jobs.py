"""Bounded recovery from a failed Hopsworks materialization job.

`insert` sends rows to Kafka and then starts a job that writes the offline
table. If the job fails the rows are still queued, so the fix is to run the job
again, never to insert again. A job is rerun only after every execution has
finished and the latest one did not succeed. The caller then reads back and
compares.

Messages name the group and the job status only: no SDK error text.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Callable

from src.feature_store import ingestion as ing

# Waits before each rerun. Job run time comes on top of these.
RETRY_DELAYS = (60, 180)


class JobFailed(RuntimeError):
    pass


def report(text: str) -> None:
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else ""
    print(prefix + text, flush=True)


def _is_job_failure(exc: BaseException) -> bool:
    # By name, so that the SDK is not needed to import this module.
    return type(exc).__name__ == "JobExecutionException"


def _last_status(group) -> str | None:
    runs = ing.executions(group)
    if not runs:
        return None
    return max(runs, key=_submitted).final_status


def _submitted(run) -> datetime:
    """Execution ids are not in time order, so only the submission time counts.

    A missing or unreadable time raises: guessing could hide a failed job.
    """
    return datetime.fromisoformat(run.submission_time)


def _all_stored(group, present: Callable | None) -> bool:
    if present is None:
        return False
    try:
        return bool(present())
    except Exception as exc:  # a rerun inserts nothing, so it is still safe
        report(f"{group.name}: could not check stored keys ({type(exc).__name__})")
        return False


def rerun(group, sleep: Callable = time.sleep, present: Callable | None = None) -> None:
    """Run the job again, at most len(RETRY_DELAYS) times.

    `present` returns True if every key that was sent is already stored.
    """
    total = len(RETRY_DELAYS)
    for attempt, delay in enumerate(RETRY_DELAYS, 1):
        report(f"{group.name}: materialization job failed; "
               f"rerun {attempt} of {total} in {delay} s")
        sleep(delay)
        ing.wait_for_jobs(group, sleep)  # never start beside a running execution
        if _all_stored(group, present):
            report(f"{group.name}: recovered, every key is already stored")
            return
        # With keys to check, a successful job alone is not proof.
        if present is None and _last_status(group) == "SUCCEEDED":
            report(f"{group.name}: recovered, another execution succeeded")
            return
        try:
            status = group.materialization_job.run(await_termination=True).final_status
        except Exception as exc:
            if not _is_job_failure(exc):
                report(f"{group.name}: could not rerun the job ({type(exc).__name__})")
                raise
            status = "FAILED"
        if status == "SUCCEEDED":
            report(f"{group.name}: recovered on rerun {attempt}")
            return
        report(f"{group.name}: rerun {attempt} ended {status}")
    report(f"{group.name}: still failing after {total} reruns; read the Hopsworks job log")
    raise JobFailed(f"{group.name}: job still failing after {total} reruns")


def recover(group, existed: bool, sleep: Callable = time.sleep) -> None:
    """Before reading: finish rows left queued by an earlier failed job.

    Without this they look missing and would be inserted a second time.
    """
    if not existed:
        return
    ing.wait_for_jobs(group, sleep)
    if _last_status(group) not in (None, "SUCCEEDED"):  # FAILED, KILLED, ...
        rerun(group, sleep)


def insert(group, frame, options: dict, sleep: Callable = time.sleep,
           present: Callable | None = None) -> None:
    """One insert. A failed job is rerun; a failed insert is raised as it is."""
    try:
        group.insert(frame, operation="upsert", wait=True, write_options=options)
    except Exception as exc:
        if not _is_job_failure(exc):
            raise
        rerun(group, sleep, present)
