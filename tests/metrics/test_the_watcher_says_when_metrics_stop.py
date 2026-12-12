"""The control watcher says when no metric has been collected for ten minutes, at any hour, until rows come back.

G-12 (2.1): on 2026-12-08 04:41-04:56Z every metric stopped for 15 minutes and it was found by reading the
store after a deploy, not from an alert. The four metrics passes were running - held, not failing - so no
run failed, none was overdue, and the control summary said all OK. The rows are the signal: INSTANCE_STATUS
alone lands every 30 seconds on every collected target.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from dbabrain.db import ops_status
from dbabrain.lib.telegram_severity import classify_message

NOW = datetime(2026, 12, 8, 4, 56, tzinfo=timezone.utc)


class _Store:
    def __init__(self, path, newest=None, table=True):
        self.path = path
        conn = sqlite3.connect(path)
        if table:
            conn.execute("CREATE TABLE metric_results (metric_code TEXT, collected_at TEXT)")
            if newest is not None:
                conn.execute("INSERT INTO metric_results VALUES ('INSTANCE_STATUS', ?)",
                             (newest.strftime("%Y-%m-%dT%H:%M:%SZ"),))
        conn.commit()
        conn.close()

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


def test_fifteen_minutes_with_no_metric_is_silence(tmp_path):
    store = _Store(tmp_path / "s.sqlite", newest=NOW - timedelta(minutes=15))
    silent = ops_status.metrics_silence(store, now=NOW, after_seconds=600, scheduled=True)
    assert silent == {"newest": "2026-12-08T04:41:00Z", "seconds": 900}


def test_a_row_a_minute_ago_is_not(tmp_path):
    store = _Store(tmp_path / "s.sqlite", newest=NOW - timedelta(minutes=1))
    assert ops_status.metrics_silence(store, now=NOW, after_seconds=600, scheduled=True) is None


def test_a_new_install_and_a_node_without_metrics_have_nothing_to_say(tmp_path):
    assert ops_status.metrics_silence(_Store(tmp_path / "a.sqlite"), now=NOW, after_seconds=600,
                                      scheduled=True) is None
    assert ops_status.metrics_silence(_Store(tmp_path / "b.sqlite", table=False), now=NOW, after_seconds=600,
                                      scheduled=True) is None
    old = _Store(tmp_path / "c.sqlite", newest=NOW - timedelta(days=3))
    assert ops_status.metrics_silence(old, now=NOW, after_seconds=600, scheduled=False) is None


def test_only_an_active_metrics_command_counts_as_scheduled():
    assert ops_status._metrics_scheduled([{"command_text": "python -m dbabrain.metrics.cli collect"}])
    assert not ops_status._metrics_scheduled([{"command_text": "python -m dbabrain.reports.cli build"}])


def test_the_alert_and_the_summary_lead_with_it_critical():
    status = {"apps": [], "failing": [], "overdue": [], "window_hours": 24, "generated_at": "2026-12-08T04:56:00Z",
              "lockdown": None, "metrics_silent": {"newest": "2026-12-08T04:41:00Z", "seconds": 900}}
    alert = ops_status.format_metrics_silent_alert(status)
    assert classify_message(alert) == "critical" and "no metric collected for" in alert
    summary = ops_status.format_summary(status)
    assert summary.splitlines()[0].startswith("dbabrain control: CRITICAL - no metric collected")
    assert classify_message(summary) == "critical"
