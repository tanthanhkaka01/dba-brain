"""The restore page names each SQL Server database that no backup runs for (1.533).

The operator, 2026-12-10 (translated): *fix the restore report: also show the MSSQL databases no backup
runs for, each database's name is enough (leave out the MSSQL databases that need no backup)* - and
then: *everything belongs in config json, automatic, easy to change; do not list the databases that run
no backup by hand, take them from the metric results.* The page drew a calendar for every database with
a backup and said "2 / 3 databases"; the third was never named, and an instance with no backup at all
was not on the page. The databases come from what each instance reported (``DATABASE_CONFIG``, the last
three days), so a new database appears and a dropped one goes with nothing to edit; the ones no backup
is asked of are ``reports_config.json`` ``backup_exempt_databases``, never a list in the code.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from dbabrain.lib import data_sources
from dbabrain.reports import backup_restore_report as page

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)


def _catalog(tmp_path, backups: dict[str, list[str]]):
    from dbabrain.db.backup_catalog import BackupCatalogStore

    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    for server, databases in backups.items():
        for database in databases:
            catalog.record_backup_file(server_id=server, backup_id="X", engine="sqlserver",
                                       file_name=f"{database}_FULL.bak", file_type="FULL", database_name=database,
                                       file_path=f"/b/{server}/{database}_FULL.bak", verdict="ok", size_bytes=10,
                                       checksum_after_backup="0" * 64, backup_ended_at="2026-12-09T01:00:00Z")
    return catalog


def _reported(server: str, *names: str) -> dict[tuple[str, str], str]:
    return {(server, name): "FULL" for name in names}


def test_a_database_the_instance_reports_with_no_backup_is_named_in_its_card_header(tmp_path):
    catalog = _catalog(tmp_path, {"S1": ["APP", "Tpro_Stag"]})
    on_instance = page.instance_databases(_reported("S1", "APP", "Tpro_Stag", "Archive2019", "master", "tempdb"),
                                          exempt=("tempdb",))
    section = page.render_calendars(catalog, now=NOW, minutes=0, on_instance=on_instance)
    header = re.search(r"<div class='card-header'>(.*?)</div>", section).group(1)
    # Up by the count it explains, not after a row of calendars (the operator, 2026-12-11).
    missing = re.search(r"<span class='rp-missing'[^>]*>(.*?)</span>$", header).group(1)
    assert header.index("databases</span>") < header.index("rp-missing")
    # Each name, in the instance's own spelling; the exempt one is not there, an unexempt system one is.
    assert "No dbabrain backup (2):" in missing and "Archive2019, master" in missing
    assert "tempdb" not in section and "APP," not in missing
    assert "2 / 4 databases" in section


def test_every_database_backed_up_names_none(tmp_path):
    catalog = _catalog(tmp_path, {"S1": ["APP"]})
    on_instance = page.instance_databases(_reported("S1", "app", "tempdb"), exempt=("TEMPDB",))
    section = page.render_calendars(catalog, now=NOW, minutes=0, on_instance=on_instance)
    assert "rp-missing" not in section and "1 / 1 databases" in section


def test_an_instance_with_no_backup_at_all_is_on_the_page_with_every_database_named(tmp_path):
    catalog = _catalog(tmp_path, {"S1": ["APP"]})
    on_instance = page.instance_databases({**_reported("S1", "APP"), **_reported("S2", "HR", "Payroll"),
                                           **_reported("RETIRED", "Old")})
    section = page.render_calendars(catalog, servers={"S1", "S2"}, now=NOW, minutes=0, on_instance=on_instance)
    card = section[section.index("<h3 class='card-title'>S2</h3>"):]
    assert "0 / 2 databases" in card and "No dbabrain backup (2):</span> HR, Payroll" in card
    assert "RETIRED" not in section, "an instance the register no longer lists is not drawn"


def test_a_failed_collection_names_no_database(tmp_path):
    from dbabrain.db.metric_store import MetricStore

    store = MetricStore(tmp_path / "store.sqlite")
    store.initialize(force=True)
    with store.connect() as conn:
        conn.execute("INSERT INTO metric_runs (run_id, started_at, status) VALUES (1, '2026-12-09T18:00:00Z', 'done')")
        for item, value, status in (("APP", "FULL", "OK"), (None, None, "WARNING")):
            conn.execute("INSERT INTO metric_results (run_id, server_id, metric_code, metric_item, metric_value, status, "
                         "collected_at) VALUES (1, 'S1', 'DATABASE_CONFIG', ?, ?, ?, '2026-12-09T18:00:00Z')",
                         (item, value, status))
        conn.commit()
    values = store.latest_values(metric_code="DATABASE_CONFIG", since="2026-12-08T00:00:00Z")
    assert values == {("S1", "APP"): "FULL"}


def test_the_exempt_databases_are_read_from_the_reports_config(tmp_path):
    (tmp_path / "reports_config.json").write_text(json.dumps(
        {"reports": [], "backup_exempt_databases": {"SQLServer": ["tempdb", " model "], "oracle": "TEMP"}}),
        encoding="utf-8")
    assert data_sources.backup_exempt_databases(tmp_path) == {"sqlserver": ("tempdb", "model"), "oracle": ("TEMP",)}
    (tmp_path / "reports_config.json").write_text(json.dumps({"reports": []}), encoding="utf-8")
    assert data_sources.backup_exempt_databases(tmp_path) == {}, "nothing stated, nothing left out"
    assert data_sources.backup_exempt_databases(tmp_path / "absent") == {}


def test_no_database_name_is_written_in_the_page_code_and_the_shipped_config_states_tempdb():
    code = (ROOT / "dbabrain" / "reports" / "backup_restore_report.py").read_text(encoding="utf-8")
    for name in ("tempdb", "msdb", "master", "model"):
        assert f'"{name}"' not in code and f"'{name}'" not in code
    shipped = json.loads((ROOT / "dbabrain" / "reports" / "catalogue" / "reports_config.json").read_text(encoding="utf-8"))
    assert shipped["backup_exempt_databases"] == {"sqlserver": ["tempdb"]}
    reference = (ROOT / "dbabrain" / "common" / "catalogue" / "shared_config_objects.json").read_text(encoding="utf-8")
    assert '"field": "backup_exempt_databases"' in reference, "the field is in the config reference"
