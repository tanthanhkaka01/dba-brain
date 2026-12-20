"""`DBCC CHECKDB` after a restore is a choice on the entry, and a failed check is called what it is.

On 2026-09-24 `ACME_RESTORE_DRILL_01` restored and recovered all 13 databases, then
reported *restore failed for 2 database(s): APPINST, SALESDB*. What failed was the check afterwards:
the target, a SQL Server container, could not create the check's internal snapshot (Msg 1823 /
7928) and killed the session. "Restore failed" sent the operator to the backups and the copy, which
were fine. And the check ran on every database of every restore, with no way to say "not here".

So: `checkdb` on the restore entry (default true - an upgrade must not quietly weaken every drill);
false skips it and says so; a failed check is `CHECK_FAILED`, not `FAILED`, and the message says
*restored and recovered, integrity check failed*, with SQL Server's message numbers. It still fails
the run and still holds back retention cleanup - only the words changed.
"""

from __future__ import annotations


import pytest


from dbabrain.lib import shared_objects

# Its restore targets are lab machines the tests do not list in an inventory; a target whose
# environment nothing states is refused since 0.39.0 (D-39.6) - see tests/conftest.py.
pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

def test_the_reference_describes_the_switch(tmp_path):
    entry = shared_objects.describe("restore_entry")
    assert "checkdb" in [f["field"] for f in entry["fields"]]
    assert shared_objects.check_record("restore_entry", {"restore_id": "R", "checkdb": False},
                                       where="t") == [] or all(
        f["field"] != "checkdb" for f in shared_objects.check_record(
            "restore_entry", {"restore_id": "R", "checkdb": False}, where="t"))
