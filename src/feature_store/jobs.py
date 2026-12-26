"""Bounded recovery from a failed Hopsworks materialization job.

`insert` sends rows to Kafka and then starts a job that writes the offline
table. If the job fails the rows are still queued, so the fix is to run the job
again, never to insert again. The caller then reads back and compares.
"""

from __future__ import annotations

import time
from typing import Callable

from src.feature_store import ingestion as ing

# Waits before each rerun. With two job runs this stays well under 15 minutes.
RETRY_DELAYS = (60, 180)


class JobFailed(RuntimeError):
    pass


def _is_job_failure(exc: BaseException) -> bool:
    # By name, so that the SDK is not needed to import this module.
    return type(exc).__name__ == "JobExecutionException"


def _last_status(group) -> str | None:
    runs = ing.executions(group)
    if not runs:
        return None
    # Execution ids increase; the listing order is not documented.
    return max(runs, key=lambda run: getattr(run, "id", 0)).final_status


def rerun(group, sleep: Callable = time.sleep) -> None:
    """Run the job again, at most len(RETRY_DELAYS) times."""
    for delay in RETRY_DELAYS:
        sleep(delay)
        ing.wait_for_jobs(group, sleep)
        if _last_status(group) == "SUCCEEDED":
            return  # another run already picked the rows up
        try:
            run = group.materialization_job.run(await_termination=True)
        except Exception as exc:
            if not _is_job_failure(exc):
                raise
            continue
        if run.final_status == "SUCCEEDED":
            return
    raise JobFailed(f"{group.name}: job still failing after {len(RETRY_DELAYS)} reruns")


def recover(group, existed: bool, sleep: Callable = time.sleep) -> None:
    """Before reading: finish rows left queued by an earlier failed job.

    Without this they look missing and would be inserted a second time.
    """
    if not existed:
        return
    ing.wait_for_jobs(group, sleep)
    if _last_status(group) == "FAILED":
        rerun(group, sleep)


def insert(group, frame, options: dict, sleep: Callable = time.sleep) -> None:
    """One insert. A failed job is rerun; a failed insert is raised as it is."""
    try:
        group.insert(frame, operation="upsert", wait=True, write_options=options)
    except Exception as exc:
        if not _is_job_failure(exc):
            raise
        rerun(group, sleep)
