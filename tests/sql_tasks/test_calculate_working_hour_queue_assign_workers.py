"""The queue drain gives every day of one employee to one worker, in QueueId order.

Splitting by row number ran consecutive days of the same employee at once, and their persist
steps deadlocked on the cascade from emp.EmployeeTimeKeeping (production, 2026-12-08: 359 of
371 deadlocks in 24 hours).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "assets" / "tasks" / "python" / "calculate_working_hour_queue.py"
if not SCRIPT.exists():
    pytest.skip("the program is the operator\'s own SQL task (assets/) and does not ship", allow_module_level=True)


def _load():
    spec = importlib.util.spec_from_file_location("calculate_working_hour_queue", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(queue_id: int, emp: int, day: int) -> dict:
    return {"QueueId": queue_id, "TransDate": f"2026-12-{day:02d}", "CompanyId": 1, "EmployeeProfileId": emp}


def test_one_employee_stays_on_one_worker_in_queue_order():
    module = _load()
    # consecutive days of three employees, queued interleaved and out of QueueId order
    rows = [_row(q, emp, day) for q, (emp, day) in enumerate(
        [(1001, 1), (1001, 2), (2002, 1), (1001, 3), (3003, 1), (2002, 2), (1001, 4)], 1)]
    rows.reverse()

    buckets = module.assign_workers(rows, 10)

    for emp in (1001, 2002, 3003):
        holders = [w for w, bucket in buckets.items() if any(r["EmployeeProfileId"] == emp for r in bucket)]
        assert len(holders) == 1, f"employee {emp} is split over workers {holders}"
    for bucket in buckets.values():
        ids = [r["QueueId"] for r in bucket]
        assert ids == sorted(ids)
    assert sorted(r["QueueId"] for b in buckets.values() for r in b) == list(range(1, 8))


def test_whole_scope_rows_share_one_worker():
    module = _load()
    rows = [_row(1, -1, 1), _row(2, 1001, 1), _row(3, -1, 2)]

    buckets = module.assign_workers(rows, 4)

    holders = {w for w, bucket in buckets.items() for r in bucket if r["EmployeeProfileId"] == -1}
    assert len(holders) == 1
    assert all(0 <= w < 4 for w in buckets)
