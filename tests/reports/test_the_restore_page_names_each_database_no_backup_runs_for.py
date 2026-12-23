"""The restore page names each SQL Server database dbabrain does not back up, beside the count it explains (1.533).

The operator, 2026-12-10 (translated): *fix the restore report: also show the MSSQL databases no backup runs for, each
database's name is enough (leave out the MSSQL databases that need no backup)* - and then: *do not list the databases
that run no backup by hand, take them from the metric results.* The page drew a calendar for every database with a
backup and said "2 / 3 databases"; the third was never named, and an instance with no backup at all was not on the page.

Which databases need none was a list of this page's own (``reports_config.json`` ``backup_exempt_databases``) beside the
policy's, and the two answered differently: 21 databases here, 20 on every other page of one server on 2026-12-22. The
policy alone says it now (2.7.0.46), and a database its server's own jobs back up is not called one nobody does.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from dbabrain.common import config_upgrade
from dbabrain.lib import backup_policy
from dbabrain.reports import backup_catalog_sections as sections
from dbabrain.reports import backup_restore_report as page

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)
POLICY = {"defaults": {"types": {"FULL": {"required": True, "warn_hours": 30, "critical_hours": 48}}},
          "exclude_databases": ["ReportServerTempDB"],
          "overrides": [{"database_name": "master", "types": {"FULL": {"required": False}}}]}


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


def _reported(server: str, **databases: str) -> dict[str, dict]:
    """The policy's answer over what ``server`` reported: each database ``dbabrain``, ``own`` or ``never`` backed up."""
    rows = [{"metric_code": "BACKUP_LAST_RESULT", "metric_item": f"{name} / FULL", "metric_value": "-1" if by == "never" else "5",
             "message": f"database={name}, recovery_model=SIMPLE, backup_type={'UNKNOWN' if by == 'never' else 'FULL'}, "
                        "backup_finish_date=NULL" + ("" if by == "never" else ", evidence=" + (
                            "backup_catalog" if by == "dbabrain" else "server_history"))} for name, by in databases.items()]
    return {server: backup_policy.evaluate_backup_policy(rows, server_id=server, policy=POLICY, now=NOW.replace(tzinfo=None))}


def _section(catalog, judged: dict[str, dict], register=("S1", "S2")) -> str:
    instances = sections.build_instances(catalog.coverage(), judged=judged, proofs=[],
                                         records={server.lower(): {"server_id": server} for server in register})
    return page.render_calendars(catalog, servers=set(register), now=NOW, minutes=0, instances=instances)


def test_a_database_the_instance_reports_with_no_backup_is_named_in_its_card_header(tmp_path):
    catalog = _catalog(tmp_path, {"S1": ["APP", "Tpro_Stag"]})
    section = _section(catalog, _reported("S1", APP="dbabrain", Tpro_Stag="dbabrain", Archive2019="never", HR="own",
                                          master="never", ReportServerTempDB="never"))
    header = re.search(r"<div class='card-header'>(.*?)</div>", section).group(1)
    # Up by the count it explains, not after a row of calendars (the operator, 2026-12-11).
    missing = re.search(r"<span class='rp-missing'[^>]*>(.*?)</span>$", header).group(1)
    assert header.index("databases</span>") < header.index("rp-missing")
    # Each name, in the instance's own spelling; whoever takes it is told apart from nobody.
    assert "Nobody backs up (1):</span> Archive2019" in missing and "Backed up by its server's own jobs (1):</span> HR" in missing
    assert "2 / 4 databases" in section
    assert "master" not in section and "ReportServerTempDB" not in section, "let off, left out - by the policy, as everywhere"


def test_every_database_backed_up_names_none(tmp_path):
    section = _section(_catalog(tmp_path, {"S1": ["APP"]}), _reported("S1", app="dbabrain", master="never"))
    assert "rp-missing" not in section and "1 / 1 databases" in section


def test_an_instance_with_no_backup_at_all_is_on_the_page_with_every_database_named(tmp_path):
    catalog = _catalog(tmp_path, {"S1": ["APP"]})
    section = _section(catalog, {**_reported("S1", APP="dbabrain"), **_reported("S2", HR="never", Payroll="never"),
                                 **_reported("RETIRED", Old="never")})
    [row] = [part for part in section.split("id='not-ours'")[1].split("<tr>") if ">S2<" in part]
    assert ">HR, Payroll</td>" in row
    assert "<h3 class='card-title'>S2</h3>" not in section, "no card with a header and nothing under it (2.7.0.48)"
    assert "RETIRED" not in section, "an instance the register no longer lists is not drawn"


def test_no_database_name_is_written_in_the_page_code_and_no_list_of_its_own_is_configured():
    for name in ("backup_restore_report.py", "backup_catalog_sections.py"):
        code = (ROOT / "dbabrain" / "reports" / name).read_text(encoding="utf-8")
        for database in ("tempdb", "msdb", "master", "model"):
            assert f'"{database}"' not in code and f"'{database}'" not in code
    shipped = json.loads((ROOT / "dbabrain" / "reports" / "catalogue" / "reports_config.json").read_text(encoding="utf-8"))
    assert "backup_exempt_databases" not in shipped


def test_upgrade_config_takes_the_pages_own_list_out_and_says_what_it_held(tmp_path):
    path = tmp_path / "reports_config.json"
    path.write_text(json.dumps({"reports": [], "backup_exempt_databases": {"sqlserver": ["tempdb", "OldCopy"]}}), encoding="utf-8")
    request = {"data_dir": str(tmp_path), "dry_run": False, "steps": ["backup-evidence"]}
    [change] = [change for step in config_upgrade.upgrade(request)[1]["steps"] for file in step["files"]
                for change in file["changes"]]
    assert "OldCopy" in change["value"] and "backup_policy.json" in change["value"]
    assert json.loads(path.read_text(encoding="utf-8")) == {"reports": []}
    assert config_upgrade.upgrade(request)[1]["steps"][0]["records_changed"] == 0
