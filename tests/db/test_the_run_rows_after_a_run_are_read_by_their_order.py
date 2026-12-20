"""The run rows written since a run are read by their own order, all of them (2.5.0.14).

An offload looks back for a backup still waiting for its encryption. By time it could miss the row it needs: a virtual
machine's clock may be set back a minute between the two rows. By the newest N it did miss it, once N rows had passed.
"""

from __future__ import annotations

from dbabrain.db import DbaBrainStore
from dbabrain.db.job_runs import JobRun


def _run(store, code, created_at):
    return store.insert_job_run(JobRun(job_code=code, status="DONE", level="logging", message="x", started_at=created_at))


def test_every_row_of_the_job_after_the_run_is_answered_oldest_first(tmp_path):
    store = DbaBrainStore(tmp_path / "runtime.sqlite")
    before = _run(store, "offload.A", "2026-12-01T11:59:00Z")
    backup = _run(store, "backup.A", "2026-12-01T12:00:30Z")
    # The clock was set back between the backup and its offload.
    wanted = [_run(store, "offload.A", "2026-12-01T11:59:40Z") for _ in range(60)]
    _run(store, "offload.B", "2026-12-01T12:05:00Z")

    found = [row["log_id"] for row in store.job_runs_after("offload.A", after_log_id=backup)]

    assert found == wanted
    assert before not in found
