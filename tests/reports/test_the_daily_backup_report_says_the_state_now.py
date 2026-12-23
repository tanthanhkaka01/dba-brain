"""The daily backup report says what is true now, as the pages say it (2.7.0.49).

It was a count of events over seven days. Every line showed the week's worst grade and largest age as today's, a database
never backed up printed *age=unknown*, *FULL events: 641/641 OK* was 100 % on any day because only a backup that happened
is an event, and it read SQL Server alone. Here one node's store is read as the reports app reads it, and the message is
held against the Backups page of the same moment.
"""

from __future__ import annotations

import pytest

from dbabrain.lib import backup_policy
from dbabrain.reports.backup_health_report import backup_health_text
from test_a_backup_card_says_what_is_true_from_the_rows_to_the_reader import DAY, SERVER
from test_an_oracle_and_a_postgresql_backup_is_judged_by_the_catalog import _Oracle
from test_one_server_has_one_answer_on_every_page import WHOLE, Node, _whole


@pytest.fixture
def node(tmp_path, monkeypatch):
    return Node(tmp_path, monkeypatch)


def test_a_backup_that_was_late_last_week_is_not_late_today(node):
    """The case that failed: 25 h on one evening of the week, 6 h now, printed ``age=25h/WARNING``."""
    _whole(node, "PAYDB")
    node.collect("BACKUP_LAST_RESULT", node.last_result({**WHOLE, "LOG": 5 * DAY + 400}, at=5 * DAY), at=5 * DAY)
    node.read(("PAYDB", WHOLE))
    text = node.telegram()
    assert "Servers: 1 compliant" in text and "Databases: 1 of 1 within policy; 0 backed up by nobody" in text
    assert "[WITHIN POLICY]" in text and "VIOLATED]" not in text and "AGING]" not in text


def test_a_database_never_backed_up_is_the_first_thing_said_of_its_server(node):
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE), ("AMS", {}))
    text, pages = node.telegram(), node.pages()
    assert f"- {SERVER}: 1 of 2 within policy. Nobody backs up AMS: never backed up" in text
    assert "Nobody backs up AMS: never backed up" in pages["backup"], "the page's own words"
    assert "unknown" not in text and "events" not in text and "SQLite" not in text


def test_a_job_that_failed_last_night_leads_the_message_whatever_its_backups_say(node):
    """43.20: its nightly full failed four nights running, and nothing in the message said so."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    node.collect("BACKUP_JOB_STATUS", [
        {"metric_item": "01_Backup_ALL_FULL_Night", "metric_value": "FAILED", "metric_unit": "", "status": "CRITICAL",
         "message": "backup_job=01_Backup_ALL_FULL_Night, last_status=FAILED, last_run_datetime=2026-12-22 22:00:00"},
        {"metric_item": "02_Log", "metric_value": "SUCCEEDED", "metric_unit": "", "status": "OK", "message": "backup_job=02_Log"}])
    text = node.telegram()
    assert "Backup jobs whose last run failed: 1" in text and "02_Log" not in text
    assert text.index("[BACKUP JOBS FAILED]") < text.index("[WITHIN POLICY]")
    assert f"- {SERVER}: 01_Backup_ALL_FULL_Night: last_status=FAILED, last_run_datetime=2026-12-22 22:00:00" in text


def test_drills_that_failed_are_said_apart_from_backups_nobody_restored(node):
    _whole(node, "PAYDB", "APP")
    node.read(("PAYDB", WHOLE), ("APP", WHOLE))
    node.restore("PAYDB", 5, phase="error", why="no space left")
    text = node.telegram()
    assert "Restores: 0 of 2 databases proven; 1 never restored with success, 1 not drilled yet" in text
    assert "PAYDB: never restored with success" not in text.split("[RESTORES NOT PROVEN]")[0]
    assert "no space left" in text.split("[RESTORES NOT PROVEN]")[1]


def test_the_week_behind_it_is_never_read(node, monkeypatch):
    """A week of 46,000 rows kept the message from ever finishing (2026-12-19): only each metric's newest collection is
    asked of the store."""
    from dbabrain.db.metric_store import MetricStore

    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    for reader in ("fetch_results_since", "fetch_health_metrics"):
        monkeypatch.setattr(MetricStore, reader, lambda *_a, **_k: pytest.fail("the whole window was read"))
    assert "Servers: 1 compliant" in node.telegram()


def test_an_oracle_server_is_in_the_message(tmp_path, monkeypatch):
    oracle = _Oracle(tmp_path, monkeypatch)
    oracle.backup("full", 50 * 60)
    oracle.collect("BACKUP_LAST_RESULT", oracle.script_rows())
    text = oracle.telegram()
    assert "Servers: 1 policy violated" in text and f"- {SERVER}: 0 of 1 within policy." in text


def test_an_install_with_nothing_backed_up_says_so_and_is_no_error(tmp_path, monkeypatch):
    assert "Servers: none - no backup is read or held of any server yet" in Node(tmp_path, monkeypatch).telegram()


def test_a_long_list_of_databases_is_counted_past_the_first_few():
    records = [{"database": f"DB{n:02d}", "status": "CRITICAL", "reason": "", "types": {}, "data_backup": None} for n in range(12)]
    instance = {"server_id": "S1", "current": True, "judged": True, "summary": {"status": "CRITICAL", "compliant": 0, "eligible": 12},
                "databases": [{"database_name": one["database"], "status": "CRITICAL", "asked": True, "record": one, "proof": None,
                               "by": backup_policy.taken_by(one)} for one in records]}
    text = backup_health_text([instance], title="T", generated="now", failed_jobs=[])
    assert "DB00, DB01, DB02, DB03, DB04, +7 more (12): never backed up" in text and "DB05" not in text
