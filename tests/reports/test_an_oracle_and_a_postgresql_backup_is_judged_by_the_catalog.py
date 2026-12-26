"""An Oracle and a PostgreSQL server dbabrain backs up get the same verdict a SQL Server does (2.7.0.43).

On 2026-12-22 two Oracle 8i servers dbabrain exports every night read UNKNOWN on their pages and NO_DATA in the SLA:
no variant of the backup metric ran on an 8i, and an export is no RMAN backup, so nothing said what the catalog held.
The fleet page's posture table listed SQL Server alone. The PostgreSQL store read OK, by the archiver's last moment and
with no word of where its copies were - a copy that had failed would have read the same.

One rule for every engine: where dbabrain takes the backup, its catalog is the evidence, handed to the metric by its own
``store_reads`` and answered by its grader. Each case is walked whole, from the rows the script writes to what a person
reads, and the script's half is what each engine's file really answers - the 8i rows were read on both servers.
"""

from __future__ import annotations

import datetime as dt

import pytest

from dbabrain.lib import backup_policy, catalog_backups
from dbabrain.lib.paths import PACKAGE_DIR
from dbabrain.lib.target_profile import TargetProfile, select_variant
from dbabrain.metrics.models import MetricTarget
from dbabrain.reports import inventory_report
from test_a_backup_card_says_what_is_true_from_the_rows_to_the_reader import (
    DAY, IP, POLICY, REPOSITORY, SERVER, Estate)

READERS = ("server page", "fleet page", "SLA")


class _Oracle(Estate):
    """An Oracle 8i in NOARCHIVELOG: its control file holds no RMAN record, dbabrain exports it every night."""

    engine, platform_text = "oracle", "Oracle 8i"
    file_types = {"full": "EXP_DUMP", "diff": "RMAN_L1", "log": "ARCHIVELOG"}
    target = MetricTarget(target_id=f"{SERVER}/oracle/PAYDB", server_id=SERVER, ip=IP, db_type="oracle", db_name="",
                          credential_name="", platform="windows")
    model = "SIMPLE"

    def script_rows(self, **types: float | None) -> list[dict]:
        """``legacy_8i/022``'s rows: every type, each never backed up as far as the server knows - or ``types``' ages."""
        rows = []
        for kind in ("FULL", "DIFF", "LOG"):
            age = types.get(kind)
            finish = "NULL" if age is None else (self.ago(age)).strftime("%Y-%m-%d %H:%M:%S")
            rows.append({"metric_item": f"PAYDB / {kind}", "metric_value": "-1" if age is None else str(int(age // 60)),
                         "metric_unit": "hours_since_last_backup", "status": "OK",
                         "message": f"database=PAYDB, recovery_model={self.model}, backup_type={kind}, "
                                    f"backup_finish_date={finish}, age_minutes={'NULL' if age is None else int(age)}"})
        return rows


class _Rman(_Oracle):
    platform_text, model = "Oracle 19c", "FULL"
    file_types = {"full": "RMAN_L0", "diff": "RMAN_L1", "log": "ARCHIVELOG"}


class _Postgres(_Oracle):
    engine, code, platform_text, model = "postgresql", "POSTGRES_BACKUP_LAST_RESULT", "PostgreSQL 18", "FULL"
    file_types = {"full": "FULL_BASE", "diff": "INCR_BASE", "log": "WAL"}
    target = MetricTarget(target_id=f"{SERVER}/postgresql/PAYDB", server_id=SERVER, ip=IP, db_type="postgresql",
                          db_name="", credential_name="", platform="linux", container_name="PAYDB")

    def backup(self, level, minutes, **more):
        return super().backup(level, minutes, databases=(catalog_backups.WHOLE_CLUSTER,), **more)


def _all(estate) -> dict[str, str]:
    fleet, _cards = estate.fleet()
    return {"server page": estate.tile()["status"], "fleet page": fleet["status"],
            "SLA": {"PASSED": "OK", "AT_RISK": "WARNING", "FAILED": "CRITICAL"}.get(estate.sla().status, estate.sla().status)}


def _same(status: str) -> dict[str, str]:
    return dict.fromkeys(READERS, status)


@pytest.fixture
def oracle(tmp_path, monkeypatch):
    return _Oracle(tmp_path, monkeypatch)


@pytest.fixture
def rman(tmp_path, monkeypatch):
    return _Rman(tmp_path, monkeypatch)


@pytest.fixture
def postgres(tmp_path, monkeypatch):
    return _Postgres(tmp_path, monkeypatch)


# ------------------------------------------------------------------------------- Oracle


def test_an_oracle_exported_last_night_is_within_policy_on_every_page(oracle):
    oracle.backup("full", 21 * 60, state="pruned")
    oracle.collect("BACKUP_LAST_RESULT", oracle.script_rows())
    assert _all(oracle) == _same("OK")
    assert f"kept on {REPOSITORY}, newest FULL 21h ago" in oracle.tile()["detail"]


def test_an_oracle_whose_export_stopped_is_red_on_every_page(oracle):
    oracle.backup("full", 50 * 60)
    oracle.collect("BACKUP_LAST_RESULT", oracle.script_rows())
    assert _all(oracle) == _same("CRITICAL")


def test_an_oracle_nobody_backs_up_is_said_so_and_not_unknown(oracle):
    """The control file was read and holds none, the catalog was read and holds none: that is known."""
    oracle.collect("BACKUP_LAST_RESULT", oracle.script_rows())
    assert _all(oracle) == _same("CRITICAL")
    assert "no FULL backup on record" in oracle.tile()["detail"]


def test_an_export_whose_copy_failed_is_red(oracle):
    oracle.backup("full", 60, offload="failed")
    oracle.collect("BACKUP_LAST_RESULT", oracle.script_rows())
    assert _all(oracle) == _same("CRITICAL")
    assert f"its copy to {REPOSITORY} failed" in oracle.tile()["detail"]


def test_an_export_beside_rman_is_no_base_a_log_rolls_on(rman):
    """A dump of last night says nothing of a level 0 that is eleven days old."""
    rman.backup("full", 11 * DAY)
    rman.backup("diff", 9 * 60)
    rman.backup("log", 20)
    rman.file_types = {**rman.file_types, "full": "EXPDP_DUMP"}
    rman.backup("full", 60)
    rman.collect("BACKUP_LAST_RESULT", rman.script_rows(FULL=11 * DAY, DIFF=9 * 60, LOG=20))
    assert _all(rman) == _same("CRITICAL")
    assert "FULL 11d old" in rman.tile()["detail"]


def test_an_export_of_a_database_in_archivelog_leaves_its_logs_asked_for(oracle):
    """The policy asks the log of a database that archives; that dbabrain exports it changes nothing about its logs."""
    oracle.model = "FULL"
    oracle.backup("full", 60)
    oracle.collect("BACKUP_LAST_RESULT", oracle.script_rows())
    assert _all(oracle) == _same("CRITICAL")
    assert "no LOG backup on record" in oracle.tile()["detail"] and "no FULL" not in oracle.tile()["detail"]


@pytest.mark.parametrize("major", [8, 9])
def test_an_oracle_of_before_10g_has_sql_its_release_reads(major):
    from dbabrain.metrics.definitions import load_metric_definitions

    metric = next(m for m in load_metric_definitions(PACKAGE_DIR / "metrics" / "catalogue" / "metric_definitions.json")
                  if m.metric_code == "BACKUP_LAST_RESULT")
    chosen = select_variant([v for v in metric.variants if v.db_type == "oracle"],
                            TargetProfile(db_type="oracle", major_version=major))
    assert chosen.path.as_posix().endswith("oracle/legacy_8i/022_oracle_last_backup_result.sql")
    sql = " ".join(line.split("--")[0] for line in chosen.path.read_text(encoding="utf-8").splitlines()).upper()
    assert not [word for word in ("WITH ", " JOIN ", "CASE ") if word in f" {sql} "], "none of them is 8i's"
    assert all(name in sql for name in ("DATABASE=", "RECOVERY_MODEL=", "BACKUP_TYPE=", "BACKUP_FINISH_DATE=", "AGE_MINUTES="))


# ------------------------------------------------------------------------------- PostgreSQL


def test_a_cluster_backed_up_and_copied_is_within_policy_and_says_where(postgres):
    postgres.backup("full", 3 * DAY, state="pruned")
    postgres.backup("diff", 9 * 60)
    postgres.backup("log", 5, state="pruned")
    postgres.collect(postgres.code, postgres.script_rows(DIFF=9 * 60, LOG=1))
    assert _all(postgres) == _same("OK")
    assert f"1 database(s) kept on {REPOSITORY}, newest LOG 5 min ago" in postgres.tile()["detail"]


def test_wal_the_archiver_wrote_and_nobody_copied_is_red(postgres):
    """The archiver's last moment is a minute ago and the entry's last WAL backup three hours: until 2.7.0.43 only the
    first was read."""
    postgres.backup("full", 3 * DAY)
    postgres.backup("diff", 9 * 60)
    postgres.backup("log", 3 * 60)
    postgres.collect(postgres.code, postgres.script_rows(DIFF=9 * 60, LOG=1))
    assert _all(postgres) == _same("CRITICAL")
    assert "LOG 3h old" in postgres.tile()["detail"]


def test_a_cluster_dbabrain_takes_nothing_of_is_judged_by_its_own_disk(postgres):
    postgres.collect(postgres.code, postgres.script_rows(FULL=3 * DAY, DIFF=9 * 60, LOG=1))
    assert _all(postgres) == _same("OK")
    assert REPOSITORY not in postgres.tile()["detail"]


def test_a_container_that_could_not_be_reached_is_not_a_database_never_backed_up(postgres):
    """The script says it could not read in one row of its own name. It read as a database ``backup_last_result`` with
    no backup at all - and the cluster's own backups would have answered for it."""
    postgres.backup("full", 60)
    postgres.collect(postgres.code, [{"metric_item": "backup_last_result", "metric_value": "UNKNOWN", "metric_unit": "",
                                      # The script prints UNKNOWN; the engine stores the metric's own weight for a failure.
                                      "status": "WARNING", "message": "container 'PAYDB' not found or docker unavailable on host."}])
    [stored] = postgres.store.fetch_newest_collections(codes=[postgres.code], days=1)
    assert stored["metric_item"] == "backup_last_result"
    assert postgres.tile()["status"] == "UNKNOWN" and "never" not in postgres.tile()["detail"]


# ------------------------------------------------------------------------------- the declaration and the table


def test_a_declaration_that_does_not_ask_where_the_copies_are_is_said_and_not_read_as_no_copy():
    """A node whose ``upgrade-config`` has not run hands over backups with no word of their copies."""
    old = {"state": "ok", "backups": [{"backup_run_id": 1, "database_name": "cluster", "level": "full",
                                       "file_types": ["FULL_BASE"], "ended_at": "2026-12-22T00:00:00Z"}]}
    why = catalog_backups.unread(old, {"CATALOG_FILE_TYPES": "FULL_BASE"})
    assert "offload_state" in why and "upgrade-config" in why


@pytest.mark.parametrize("fixture, name", [("oracle", "Oracle"), ("postgres", "PostgreSQL")])
def test_the_fleet_pages_posture_table_lists_every_engine(request, fixture, name):
    estate = request.getfixturevalue(fixture)
    estate.backup("full", 60)
    estate.collect(estate.code, estate.script_rows(LOG=1))
    scope, models = estate.models()
    page = inventory_report.render_md(scope, models, [], "2026-12-22")
    table = page.split("Backup & Recovery Posture")[1].split("\n---\n")[0]
    assert IP in table and "Compliant · 1 DB" in table, table
    script = (PACKAGE_DIR / "reports" / "templates" / "inventory_report.html").read_text(encoding="utf-8")
    # The page itself: one Backup cell a row of the matrix, whatever the engine, and the Backups page for each database.
    assert "s.backup.cov" in script and 'href="backup.html"' in script, f"the page leaves {name} out"
    assert inventory_report.fleet_row(models[0])["backup"] == {"cov": models[0]["backup"]["cov"], "status": "OK"}


def test_the_kind_of_evidence_is_in_the_verdict(oracle):
    """Who took each backup is said once, for the pages that list them."""
    oracle.backup("full", 60)
    rows = oracle.collect("BACKUP_LAST_RESULT", oracle.script_rows(LOG=5))
    judged = backup_policy.evaluate_backup_policy(
        [{**row, "metric_code": "BACKUP_LAST_RESULT", "collected_at": oracle.now.isoformat()} for row in rows],
        policy=POLICY, intervals={"BACKUP_LAST_RESULT": 1800}, as_of_utc=oracle.now.astimezone(dt.timezone.utc))
    [database] = judged["databases"]
    assert (database["types"]["FULL"]["evidence"], database["types"]["FULL"]["taken_as"]) == ("backup_catalog", "export")
    assert database["types"]["LOG"]["evidence"] == "server_history"
