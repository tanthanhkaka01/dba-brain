"""A level report tells a finding again only after the time its configuration states, while it stands (2.7.0.50).

On 2026-12-21 the critical report went out 475 times and its 1,050 messages told 328 different things: a service whose
stopped state is its normal one was in 295 of them. How often a standing finding is said again is the operator's choice, so
it is a field, ``repeat_after_seconds`` of the report's entry, and none is stated as shipped: every collection is told, as
before. What a choice may not cost is held here: a finding that got worse, that came back, or that is another server's.

The collections go into a store and the report is made from it, pass by pass, as its schedule does.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import metric_run

from dbabrain.db import DbaBrainStore
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from dbabrain.lib.sql_text import apply_sql_settings
from dbabrain.metrics.models import MetricResult
from dbabrain.reports import metrics_reports
from test_index_report import SQL_068

HOUR = 3600
AGENT = ("DATABASE_STATUS", "sql_agent_service")


class Chat:
    """The critical and the warning report of one node, pass after pass: ``at`` is minutes before now."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.path, self.monkeypatch, self.runs = tmp_path / "store.sqlite", monkeypatch, 0
        DbaBrainStore(self.path).initialize()
        self.store = MetricStore(self.path)
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        monkeypatch.setattr(metrics_reports, "load_metric_targets", lambda **_: [])

    def collect(self, at: float, *readings: tuple[str, str], server: str = "S1", code: str = AGENT[0], error: str = "") -> None:
        """One collection: ``(item, status)`` of each row it wrote."""
        self.runs += 1
        self.store.insert_results(run_id=metric_run(self.store, self.runs), results=[MetricResult(
            target_id=f"{server}/sqlserver/APP", server_id=server, ip="192.0.2.1", db_type="sqlserver", db_name="APP", metric_code=code,
            metric_item=item, metric_value="Stopped", metric_unit="", status=status, importance=5, message=f"{item} is {status}",
            error_type=error or None, collected_at=(self.now - timedelta(minutes=at)).strftime("%Y-%m-%dT%H:%M:%SZ"))
            for item, status in readings])

    def told(self, at: float, *, level: str = "critical", repeat: int = 6 * HOUR) -> str:
        """What the pass ``at`` minutes ago sent; ``""`` for nothing."""
        moment = self.now - timedelta(minutes=at)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        with self.monkeypatch.context() as patch:
            patch.setattr(metrics_reports, "datetime", Clock)
            answer = metrics_reports.create_metric_report_for_level(
                sqlite_path=self.path, report_code=f"rp_metric_hourly_{level}", level=level, freshness_seconds=900,
                unreported_only=True, repeat_after_seconds=repeat)
        if not answer["report_ids"]:
            self.skipped = answer["skipped"][0]["reason"]
            return ""
        with self.store.connect() as conn:      # stored now; it was made then
            conn.execute("UPDATE reports SET created_at = ? WHERE report_id = ?",
                         (moment.strftime("%Y-%m-%dT%H:%M:%SZ"), answer["report_ids"][-1]))
            return str(conn.execute("SELECT report_text FROM reports WHERE report_id = ?", (answer["report_ids"][-1],)).fetchone()[0])


@pytest.fixture
def chat(tmp_path, monkeypatch):
    return Chat(tmp_path, monkeypatch)


def _stands(chat, minutes, **passes) -> list[str]:
    """The Agent stopped at every collection, a pass a minute after each."""
    texts = []
    for at in minutes:
        chat.collect(at, (AGENT[1], "CRITICAL"))
        texts.append(chat.told(at - 1, **passes))
    return texts


def test_with_no_time_stated_every_collection_is_told_as_before(chat):
    assert all(AGENT[1] in text and "Standing" not in text for text in _stands(chat, (30, 20, 10), repeat=0))


def test_the_same_finding_is_told_once_while_it_stands(chat):
    """The case that failed: 295 times a day."""
    first, second, third = _stands(chat, (30, 20, 10))
    assert AGENT[1] in first and (second, third) == ("", "")
    assert chat.skipped == "1 standing critical finding(s), each told less than 21600 s ago"


def test_it_is_told_again_once_the_time_is_over(chat):
    texts = _stands(chat, (500, 300, 130, 20))
    assert [bool(text) for text in texts] == [True, False, True, False], "at 0, not at 3 h 20, at 6 h 10, not 1 h 50 after that"


def test_what_is_new_is_told_beside_it_and_the_report_says_what_it_leaves_out(chat):
    _stands(chat, (30,))
    chat.collect(20, (AGENT[1], "CRITICAL"), ("PAYDB", "CRITICAL"))
    text = chat.told(19)
    assert "PAYDB" in text and f"/ {AGENT[1]}" not in text
    assert "Standing: 1 finding(s) told before and still so are not repeated here; each is told again 6h 0m after its last time." in text


def test_a_finding_that_went_and_came_back_is_told_at_once(chat):
    _stands(chat, (40,))
    chat.collect(30, (AGENT[1], "OK"))
    chat.collect(20, (AGENT[1], "CRITICAL"))
    assert AGENT[1] in chat.told(19)


def test_a_finding_whose_collection_no_longer_named_it_had_gone_too(chat):
    """A lock that ended: the next collection holds no row of it at all."""
    chat.collect(40, ("SPID=7", "CRITICAL"), code="LOCKS")
    chat.told(39)
    chat.collect(30, ("", "OK"), code="LOCKS")
    chat.collect(20, ("SPID=7", "CRITICAL"), code="LOCKS")
    assert "SPID=7" in chat.told(19)


def test_a_collection_that_failed_in_between_clears_nothing(chat):
    _stands(chat, (40,))
    chat.collect(30, ("", "WARNING"), error="CONNECT_FAILED")
    chat.collect(20, (AGENT[1], "CRITICAL"))
    assert chat.told(19) == ""


def test_a_finding_that_got_worse_is_told_by_the_other_report(chat):
    chat.collect(30, ("DISK", "WARNING"))
    assert "DISK" in chat.told(29, level="warning")
    chat.collect(20, ("DISK", "CRITICAL"))
    assert "DISK" in chat.told(19) and chat.told(18, level="warning") == ""


def test_another_servers_same_finding_is_news(chat):
    _stands(chat, (30,))
    chat.collect(20, (AGENT[1], "CRITICAL"), server="S2")
    assert "S2" in chat.told(19)


def test_as_shipped_no_report_states_a_time():
    """How often is the operator's to say; the counts of each answer are in the item. The example is what ships: this
    installation's own file states the operator's answer."""
    shipped = json.loads((DEFAULT_DATA_DIR / "reports_config.example.json").read_text(encoding="utf-8"))
    assert not [report["report_code"] for report in shipped["reports"] if report.get("repeat_after_seconds")]


def test_the_schedule_hands_the_reports_own_time_to_it(chat, monkeypatch):
    seen = {}
    monkeypatch.setattr(metrics_reports, "create_metric_report_for_level", lambda **given: seen.update(given) or {"report_ids": []})
    entry = {"report_code": "rp_metric_hourly_critical", "metric_max_age_seconds": 900, "repeat_after_seconds": 7200}
    metrics_reports._create_scheduled_report(report_code=entry["report_code"], report_config=entry, sqlite_path=chat.path,
                                             summary_limit=40, backup_days=7)
    assert seen["repeat_after_seconds"] == 7200


@pytest.mark.parametrize("folder", ["", "legacy_2008r2"])
def test_a_stopped_agent_nobody_asked_to_start_is_graded_by_a_setting(folder):
    """192.0.2.205: *Stopped*, start type Manual, in 295 reports. Critical as shipped; whether it is one is the operator's."""
    sql = (SQL_068.parent / folder / "002_sqlserver_database_status.sql").read_text(encoding="utf-8")
    assert "DECLARE @agent_not_automatic_is_down int = 1;" in sql
    assert "DECLARE @agent_not_automatic_is_down int = 0;" in apply_sql_settings(sql, {"agent_not_automatic_is_down": 0})
    grade = " ".join(sql.replace("''", "'").split())
    assert "_not_automatic_is_down = 0 AND startup_type_desc IN ('Manual', 'Disabled') THEN 'OK' ELSE 'CRITICAL'" in grade.replace("@agent", "").replace("@not", "_not")
