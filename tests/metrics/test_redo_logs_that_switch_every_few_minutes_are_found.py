"""Oracle redo logs that switch every few minutes are found before every commit waits on them.

The operator, 2026-12-10: compare dbabrain with the well-known database metrics and SRE practice and
build what is missing. Every Oracle checklist sizes the online redo logs to fill in about 15 to 20
minutes: smaller, each switch forces a checkpoint and the sessions wait on "checkpoint not complete"
or "log file switch" - every commit of the database stalls - while the archive destination fills with
small files. dbabrain read whether a group could be reused (LOG_REUSE_WAIT), never how often they
switch. REDO_LOG_SWITCHES counts the switches of each redo thread in the last hour (v$log_history):
WARNING at 12, CRITICAL at 30, the busiest hour of the last day reported only.

The collectors are SQL, so these tests hold their text; the estate's 23ai lab and an 8i production
database ran both (2026-12-11).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
MODERN = COLLECTORS / "oracle" / "115_oracle_redo_log_switches.sql"
LEGACY = COLLECTORS / "oracle" / "legacy_8i" / "115_oracle_redo_log_switches.sql"


def _definition(path: Path = CATALOGUE) -> dict:
    metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]
    return next(m for m in metrics if m["metric_code"] == "REDO_LOG_SWITCHES")


def test_one_oracle_metric_reads_every_version_from_8i_and_each_file_exists():
    definition = _definition()
    assert definition["db_type"] == "oracle" and definition["collector_type"] == "sql"
    variants = {v["name"]: v for v in definition["variants"]}
    assert variants["oracle_9i_plus"]["file"] == MODERN.relative_to(COLLECTORS).as_posix()
    assert variants["oracle_8i_legacy"]["file"] == LEGACY.relative_to(COLLECTORS).as_posix()
    assert variants["oracle_9i_plus"]["min_major_version"] == 9
    assert variants["oracle_8i_legacy"]["max_major_version"] == 8
    assert MODERN.is_file() and LEGACY.is_file()


def test_the_examples_and_the_data_ship_the_same_definition_as_the_catalogue():
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_it_reads_the_last_hour_so_it_runs_hourly():
    assert _definition()["time_window"]["repeat_interval"] == 3600


def test_six_switches_an_hour_are_a_warning_and_twelve_critical_in_both_files():
    """12 and 30 until 2.1.0 flagged only severe undersizing; Oracle's guidance is 3 to 6 an hour at most
    (audits/20261211_audit_metrics_oracle_gap.md, section 4)."""
    modern = MODERN.read_text(encoding="utf-8")
    assert re.search(r"^\s*6 AS warn_per_hour,$", modern, re.MULTILINE)
    assert re.search(r"^\s*12 AS critical_per_hour$", modern, re.MULTILINE)
    assert "last_hour >= p.critical_per_hour THEN 'CRITICAL'" in modern
    assert "last_hour >= p.warn_per_hour THEN 'WARNING'" in modern
    legacy = LEGACY.read_text(encoding="utf-8")
    # An inline params view on 8i since 1.552, one number a line, so sql_settings states them too.
    assert re.search(r"^\s*6 AS warn_per_hour,$", legacy, re.MULTILINE)
    assert re.search(r"^\s*12 AS critical_per_hour$", legacy, re.MULTILINE)
    assert ("SIGN(th.last_hour - p.critical_per_hour), -1, DECODE(SIGN(th.last_hour - p.warn_per_hour), -1, "
            "'OK', 'WARNING'), 'CRITICAL'") in legacy
    assert "', warn_at=' || TO_CHAR(p.warn_per_hour) || ', critical_at=' || TO_CHAR(p.critical_per_hour)" in legacy


def test_only_the_last_hour_is_graded_and_the_busiest_hour_of_the_day_is_reported():
    """One nightly load must not keep the metric WARNING until the next night."""
    for path in (MODERN, LEGACY):
        sql = path.read_text(encoding="utf-8")
        assert "SYSDATE - 1 / 24" in sql and "SYSDATE - 1\n" in sql
        status = sql[sql.index("AS metric_unit"):sql.index("AS status")]
        assert "peak_hour" not in status, path.name
        assert "peak_hour_24h=" in sql


def test_one_row_a_redo_thread_so_each_rac_instance_is_read_and_an_idle_one_still_answers():
    for path in (MODERN, LEGACY):
        sql = path.read_text(encoding="utf-8")
        assert "FROM v$thread t" in sql and "enabled <> 'DISABLED'" in sql
        assert "'thread_' || TO_CHAR(" in sql
        assert "minutes_between=" in sql, "the interval a reader compares with 15 to 20 minutes"


def test_the_8i_file_has_no_with_clause_which_came_in_9i():
    assert not re.search(r"^\s*WITH\b", LEGACY.read_text(encoding="utf-8"), re.M | re.I)
