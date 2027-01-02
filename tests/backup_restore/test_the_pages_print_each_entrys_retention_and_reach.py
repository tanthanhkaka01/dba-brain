"""The pages print each backup entry's retention and point-in-time reach (0.35.0, 1.233 - T3).

"Retention" to an operator means how far back a restore can reach, and with windows per file type
that is the shorter of the base and the log window - a number to print, not to infer. The reports
never read the backup app's configuration, so every backup run records it in the catalog
(``backup_runs.retention_json``, ``pitr_reach_seconds``), and the backups page and each server page
read the newest run's.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import tests.backup_restore.test_every_backup_run_records_its_files_and_their_checksums as receipts
from dbabrain.backup_restore import backup as backup_module
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import cleanup_retention as R
from dbabrain.reports import backup_catalog_sections, backup_restore_report

DAY = 86400


def _catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _job_with(value, **over):
    import dataclasses

    job = receipts._job(**over)
    raw = {R.FIELD: value}
    return dataclasses.replace(job, cleanup_retention=R.parse(raw, context="t"),
                               retention=R.parse_per_type(raw, context="t", engine=job.db_type))


def _run(catalog, job, n):
    backup_module.record_in_catalog(catalog, job, receipts._result(job, [receipts._line("APPDB", "FULL", f"/b/f{n}.bak")]),
                                    job_run_id=n, started_at=f"2026-10-2{n}T01:00:00Z", finished_at=f"2026-10-2{n}T01:10:00Z")


def test_each_run_records_its_retention_and_the_newest_is_what_is_shown(tmp_path):
    catalog = _catalog(tmp_path)
    _run(catalog, _job_with(8 * DAY), 1)
    _run(catalog, _job_with({"FULL": 14 * DAY, "LOG": 7 * DAY, "default": 14 * DAY}), 2)
    (row,) = catalog.retention_by_entry()
    assert row["pitr_reach_seconds"] == 7 * DAY
    (shown,) = backup_catalog_sections.build_retention([row])
    assert "LOG 604800s (7.0 days)" in shown["windows"] and shown["reach"] == "604800s (7.0 days)"


NOTHING_STATED = {"backup_id": "PG_WAL", "server_id": "S", "engine": "postgresql", "retention_json": '{"by_type": [], "default_seconds": null, "uniform": false}',
                  "pitr_reach_seconds": None, "started_at": "2026-12-30T08:00:00Z"}
NOW = datetime(2026, 12, 30, 9, 2, 13, tzinfo=timezone.utc)


def test_an_entry_that_states_no_retention_is_not_kept_without_a_limit():
    """A store's WAL went from its repository after 14 days, and its page said *kept, no limit by age*."""
    (shown,) = backup_catalog_sections.build_retention([{**NOTHING_STATED, "logs_gone": 0, "oldest_log_at": None}], now=NOW)
    assert shown["reach"] == "not known: the entry states none" and shown["reachSeconds"] is None


def test_the_repositorys_own_retention_is_the_reach_where_it_is_the_shorter():
    gone = {"logs_gone": 27891, "oldest_log_at": "2026-12-16T09:02:13Z"}
    (shown,) = backup_catalog_sections.build_retention([{**NOTHING_STATED, **gone}], now=NOW)
    assert shown["reach"] == "1209600s (14.0 days), the oldest log that is left" and shown["reachSeconds"] == 14 * DAY
    stated = {**NOTHING_STATED, "retention_json": json.dumps({"by_type": [["LOG", 30 * DAY]], "default_seconds": 30 * DAY, "uniform": False}), "pitr_reach_seconds": 30 * DAY}
    assert backup_catalog_sections.build_retention([{**stated, **gone}], now=NOW)[0]["reachSeconds"] == 14 * DAY
    assert backup_catalog_sections.build_retention([{**stated, "pitr_reach_seconds": 7 * DAY, **gone}], now=NOW)[0]["reach"] == "604800s (7.0 days)"


def test_how_far_back_the_logs_go_is_read_from_the_catalog(tmp_path):
    catalog = _catalog(tmp_path)
    _run(catalog, _job_with(14 * DAY), 1)
    (row,) = catalog.retention_by_entry()
    assert (row["oldest_log_at"], row["logs_gone"]) == (None, 0), "a full is no log"


def test_a_servers_list_holds_its_fulls_beside_its_logs_and_says_of_how_many():
    """The newest 500 of all were logs alone on every server that takes one each quarter of an hour, under *every file*."""
    room = backup_catalog_sections.catalog_rows()

    class Catalog:
        def server_backup_files(self, server_id, *, limit, logs):
            return [{"file_id": n + (0 if logs else 10**6), "file_type": "LOG" if logs else "FULL", "file_name": f"{logs}{n}", "backup_ended_at": f"2026-12-{29 if logs else 20}T00:00:{n % 60:02d}Z"}
                    for n in range(min(limit, 9000 if logs else 60))]

        def files_counted(self, *, server_id):
            return {"logs": 57662, "others": 60}

    rows, counted = backup_catalog_sections.load_server_files(Catalog(), "S")
    table = backup_catalog_sections.build_files(rows, [], server_id="S", counted=counted)
    assert table["ofHowMany"] == {"others": [60, 60], "logs": [room - 60, 57662]} and "FULL" in table["types"] and len(rows) == room


def test_a_kept_reach_reads_as_no_limit(tmp_path):
    catalog = _catalog(tmp_path)
    _run(catalog, _job_with({"FULL": "keep", "LOG": "keep", "default": "keep"}), 1)
    (shown,) = backup_catalog_sections.build_retention(catalog.retention_by_entry(server_id="ACME-192-0-2-250"))
    assert shown["reach"] == "kept, no limit by age"


def test_the_backups_page_has_a_retention_column_in_days_and_each_entry_in_full_on_hover(tmp_path):
    """2.0.0: one cell per instance - an instance's FULL, DIFF and LOG entries mostly keep one window, and
    a line per entry under the instance's name made the table three times as tall."""
    catalog = _catalog(tmp_path)
    _run(catalog, _job_with({"FULL": 14 * DAY, "LOG": 7 * DAY, "default": 14 * DAY}), 1)
    records = {server.lower(): {"server_id": server} for server in catalog.catalogued_servers()}
    instances = backup_catalog_sections.build_instances(catalog.coverage(), judged={}, proofs=[], records=records)
    html = backup_restore_report.render_backups(instances, retention=catalog.retention_by_entry(), records=records, minutes=0)
    assert "<th>Retention</th>" in html and "reach 7.0 days" in html
    assert "ACME_250_APPDB" in html and "point-in-time reach 604800s (7.0 days)" in html, "the title keeps the record"


def test_the_server_page_script_prints_the_line():
    from pathlib import Path

    script = (Path(backup_catalog_sections.__file__).parent / "templates" / "backup_files.js").read_text(encoding="utf-8")
    assert "function retentionLine(rows)" in script and "${retentionLine(b.retention)}" in script
