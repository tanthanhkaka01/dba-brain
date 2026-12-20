"""A lockdown is said where the operator looks, and keeps being said until somebody turns it off.

Lockdown 3 (2026-12-03 17:29:53Z, the scrub of the store's WAL) held for 34 hours and the operator
never knew (1.509, 2026-12-05: *no alert, and nothing on the report - I did not know at all*). The one
backup alert that engaged it said "gone: 3" and never the word lockdown; every control summary of
those 34 hours said *all 10 app(s) OK*; no report page said anything. Meanwhile nothing was released
at source and every writing SQL was refused.

So, the operator's words: *an alert each time control runs (or every hour, 30 minutes), and on the
report too.* The control summary leads with it, CRITICAL; a lockdown alert of its own goes out every
30 minutes at any hour, whatever the summary's hours; the step that engaged it says so; every
published page leads with it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from conftest import step_row
from dbabrain.backup_restore import backup_messages as BM
from dbabrain.db import lockdown_store, ops_status
from dbabrain.lib import page_banner
from dbabrain.lib.telegram_severity import classify_message

LOCKDOWN = {"lockdown_id": 3, "started_at": "2026-12-03T17:29:53Z", "started_by": "scrub:STORE_WAL/wal",
            "reason": "the scrub of STORE_WAL/wal found 0 changed and 3 gone stored backup file(s)"}


def _status(**over):
    values = {"apps": [{"app": "APP-BACKUP-RESTORE", "failing": False, "overdue": False, "age_seconds": 5,
                        "failed": 0, "runs": 10, "interval_seconds": 1, "last_error": ""}],
              "failing": [], "overdue": [], "window_hours": 24, "generated_at": "2026-12-04T09:00:00Z",
              "lockdown": LOCKDOWN}
    values.update(over)
    return values


# --------------------------------------------------------------------------- the control chat
def test_the_summary_leads_with_the_lockdown_and_is_critical():
    text = ops_status.format_summary(_status())
    first = text.splitlines()[0]
    assert first.startswith("dbabrain control: CRITICAL - LOCKDOWN ON since 2026-12-03T17:29:53Z")
    assert classify_message(text) == "critical"
    assert "dbabrain control: all 1 app(s) OK" in text, "the apps are still listed under it"
    assert "lockdown off --note" in text, "and how it ends"


def test_with_no_lockdown_the_summary_is_as_before():
    text = ops_status.format_summary(_status(lockdown=None))
    assert text.splitlines()[0] == "dbabrain control: all 1 app(s) OK" and "LOCKDOWN" not in text


def test_the_lockdown_alert_is_critical_and_says_why():
    text = ops_status.format_lockdown_alert(_status())
    assert classify_message(text) == "critical" and "3 gone stored backup file(s)" in text


@pytest.mark.parametrize("minutes_ago, due", [(None, True), (5, False), (29, False), (30, True), (300, True)])
def test_the_lockdown_alert_repeats_every_half_hour(minutes_ago, due):
    now = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)   # 10:00 +07 or 03:00: any hour
    last = None if minutes_ago is None else now - timedelta(minutes=minutes_ago)
    assert ops_status.lockdown_alert_is_due(last_sent=last, now=now, interval_seconds=1800) is due


def test_the_watcher_reads_the_open_lockdown_and_only_that(tmp_path):
    store = lockdown_store.LockdownStore(tmp_path / "s.sqlite")
    assert ops_status.active_lockdown(store) is None, "a store that never had one"
    store.engage(reason="three files gone", by="scrub:X")
    assert ops_status.active_lockdown(store)["reason"] == "three files gone"
    store.release(by="operator", note="false alarm")
    assert ops_status.active_lockdown(store) is None


# --------------------------------------------------------------------------- the step that engaged it
def _step3(lockdown):
    item = SimpleNamespace(db_type="postgresql", server_id="STORE-PG", backup_dir="/b", label="STORE_WAL.wal",
                           backup_id="STORE_WAL", record_chain=False)
    return BM.backup_done(item, step_row("backup_done", 3, "Backup on STORE-PG done"), result=SimpleNamespace(status="done", error_text=""),
                          started_at="2026-12-03T17:29:07Z", finished_at="2026-12-03T17:29:29Z",
                          catalog_summary={"files": 200, "verified": 200},
                          scrub={"mismatch": [], "missing": [{"file": "A"}, {"file": "B"}, {"file": "C"}]},
                          anomalies=[], markers=[], server_metadata=None, lockdown=lockdown)


def test_the_backup_step_that_engaged_it_says_lockdown():
    lines = "\n".join(_step3({"lockdown_id": 3, "already_on": False})["flow_lines"])
    assert "LOCKDOWN ON (lockdown 3, engaged by this run)" in lines
    assert "LOCKDOWN" not in "\n".join(_step3(None)["flow_lines"])


# --------------------------------------------------------------------------- the pages
def test_every_page_banner_leads_with_the_alert_it_is_given():
    markup = page_banner.render(title="Backups", alert="LOCKDOWN ON since x")
    assert markup.startswith('<!--dbo:alert--><div class="dbo-alert" role="alert">LOCKDOWN ON since x</div>')
    assert "dbo-alert" not in page_banner.render(title="Backups")
    # In the frame it opens the page's body, above everything the page says (lib.page_frame).
    from dbabrain.lib import page_kit

    framed = page_kit.inline("<html><head></head><body><h1>x</h1>" + markup + "</body></html>")
    assert '<main id="main" class="k-app__body"><div class="dbo-alert" role="alert">LOCKDOWN' in framed


def test_a_page_reads_the_lockdown_only_from_the_store_its_run_named(tmp_path):
    lockdown_store._PAGE_SOURCE.clear()
    lockdown_store._NOTICE.clear()
    assert lockdown_store.page_notice() == "", "nothing named: a test or a page by hand reads no store"
    store = lockdown_store.LockdownStore(tmp_path / "s.sqlite")
    store.engage(reason="three files gone", by="scrub:X")
    lockdown_store.watch_for_pages(tmp_path / "s.sqlite")
    try:
        assert lockdown_store.page_notice().startswith("LOCKDOWN ON since ")
        assert "three files gone" in lockdown_store.page_notice()
    finally:
        lockdown_store._PAGE_SOURCE.clear()
        lockdown_store._NOTICE.clear()


def test_once_it_is_off_the_pages_say_nothing_again(tmp_path):
    """The operator, 2026-12-05: *when the lockdown is over, the report no longer shows it.*"""
    store = lockdown_store.LockdownStore(tmp_path / "s.sqlite")
    store.engage(reason="three files gone", by="scrub:X")
    store.release(by="operator", note="false alarm")
    lockdown_store.watch_for_pages(tmp_path / "s.sqlite")
    try:
        assert lockdown_store.page_notice() == ""
        assert "dbo-alert" not in page_banner.render(title="Backups", alert=lockdown_store.page_notice())
    finally:
        lockdown_store._PAGE_SOURCE.clear()
        lockdown_store._NOTICE.clear()
