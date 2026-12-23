"""A backup card says what is true of a server dbabrain backs up and offloads - on every reader (2.7.0.39).

On 2026-12-22 the page of 192.0.2.250 was red three times over, and none of it was true. Its log backups ran every
15 minutes and every file was verified on the repository, yet the Backup tile was CRITICAL for part of each day: the
ages were whole hours, collected every two hours, held to a limit of two. master, model and msdb - which its collector
grades WARNING at most - were CRITICAL by a limit written for the operator's own databases. And the placement card said
the backups sat on the data's drive, reading the paths msdb staged them on and never the copies. The operator: *backups
are offloaded now, so the backup metric looks wrong*, and *on the same disk as the database but already offloaded: it
should not be critical*.

A false red is one half. The other is worse: a log backup that truly stopped, an offload that failed or never happened,
must still be red. So each case here is walked whole - the catalog's rows, the SQL's rows, the shipped definitions and
the engine that hands one to the other's grader, the store, and then what a person reads: the server page, the fleet
page, the SLA and the daily Telegram report. The same answer on all four.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from conftest import metric_run, restore_run, shipped_config, whole

from dbabrain.common import metric_batch
from dbabrain.db import DbaBrainStore
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import data_sources, errors
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricResult, MetricTarget
from dbabrain.metrics.storage import MetricStore
from dbabrain.reports import inventory_report, metrics_reports, server_report
from dbabrain.reports.inventory_health import build_inventory_health
from dbabrain.reports.inventory_summary import _merge_overlay
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.models import SlaPolicy

UTC = dt.timezone.utc
SERVER, IP, REPOSITORY = "ACME-192-0-2-250", "192.0.2.250", "ACME-192-0-2-118-HOST"
TARGET = MetricTarget(target_id=f"{SERVER}/sqlserver/PAYDB", server_id=SERVER, ip=IP, db_type="sqlserver", db_name="",
                      credential_name="", platform="windows")
DAY = 24 * 60
#: The operator's policy as this estate runs it: a weekly FULL, a daily DIFF, a log backup held to two hours.
POLICY = {"defaults": {
    "data_backup": {"of_types": ["FULL", "DIFF"], "required": True, "warn_hours": 30, "critical_hours": 48},
    "types": {"FULL": {"required": True, "warn_hours": 192, "critical_hours": 240},
              "DIFF": {"required": False, "warn_hours": 48, "critical_hours": 96},
              "LOG": {"required_for_recovery_models": ["FULL", "BULK_LOGGED"], "warn_hours": 1.5,
                      "critical_hours": 2}}},
    "evidence_late_after_intervals": 1.5, "evidence_late_status": "WARNING", "catalog_unread_status": "WARNING",
    "copy_failed_status": "CRITICAL", "system_databases": ["master", "model", "msdb"],
    "system_databases_at_most": "WARNING"}


def _text(moment: dt.datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Estate:
    """One server's catalog, store and configuration, and the four readers of them."""

    #: The engine, the metric its last backups are read by, and the file type its catalog keeps for each level.
    engine, code = "sqlserver", "BACKUP_LAST_RESULT"
    file_types = {"full": "FULL", "diff": "DIFF", "log": "LOG"}
    platform_text = "SQL Server 2019"
    target = TARGET

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp, self.monkeypatch = tmp_path, monkeypatch
        self.now = dt.datetime.now(UTC).replace(microsecond=0)
        self.path = tmp_path / "store.sqlite"
        DbaBrainStore(self.path).initialize()
        self.store = MetricStore(self.path)
        self.catalog = BackupCatalogStore(self.path)
        self.catalog.initialize()
        self.offload_run = restore_run(self.catalog, 1)
        self.data = tmp_path / "data"
        self.data.mkdir()
        definitions = json.loads(shipped_config("metric_definitions.json").read_text(encoding="utf-8"))
        (self.data / "metric_definitions.json").write_text(json.dumps(definitions), encoding="utf-8")
        (self.data / "db_instances.json").write_text(json.dumps({"db_instances": [whole("db_instance", {
            "server_id": SERVER, "db_type": self.engine, "service_name": "PAYDB", "ip": IP, "active": True,
            "metrics": {"enabled": True}})]}), encoding="utf-8")
        self.policy(POLICY)
        # The pages and the message read the node's register and its drill policy beside the store.
        monkeypatch.setattr(data_sources, "DEFAULT_DATA_DIR", self.data)
        monkeypatch.setattr(metrics_reports, "DEFAULT_DATA_DIR", self.data)
        (self.data / "restore_drill_policy.json").write_text(json.dumps({"restore_drill_policy": {
            "defaults": {"max_age_hours": 168, "never_drilled_status": "WARNING"}}}), encoding="utf-8")
        self.definitions = {m.metric_code: m for m in load_metric_definitions(self.data / "metric_definitions.json")}
        self.runs = 0
        self.files = 0

    def policy(self, document: dict) -> None:
        path = self.data / "backup_policy.json"
        path.write_text(json.dumps({"backup_policy": document}), encoding="utf-8")
        real = data_sources.load_backup_policy
        self.monkeypatch.setattr(data_sources, "load_backup_policy", lambda *_a, **_k: real(path))

    def ago(self, minutes: float) -> dt.datetime:
        return self.now - dt.timedelta(minutes=minutes)

    # ------------------------------------------------------------- what dbabrain recorded

    def backup(self, level: str, minutes: float, *, databases=("PAYDB",), offload: str | None = "verified",
               state: str = "present") -> int:
        """One backup run of dbabrain's that ended ``minutes`` ago, a file per database."""
        ended = _text(self.ago(minutes))
        entry = f"ACME_PAYDB_{level.upper()}"
        run = self.catalog.start_backup_run(backup_id=entry, server_id=SERVER, engine=self.engine, level=level,
                                            started_at=_text(self.ago(minutes + 1)))
        for database in databases:
            self.files += 1
            name = f"{database}_{level}_{self.files}.bak"
            file_id = self.catalog.record_backup_file(
                server_id=SERVER, backup_id=entry, backup_run_id=run, database_name=database, engine=self.engine,
                file_name=name, file_type=self.file_types[level], file_path=f"D:\\SQLBK\\{name}",
                checksum_after_backup="a" * 64, verdict="ok", size_bytes=10, backup_ended_at=ended, on_disk=1,
                offload_state="pending" if offload else None)
            if offload == "verified":
                self.catalog.set_backup_file(
                    file_id, state=state, offload_state="verified", offload_server_id=REPOSITORY,
                    offload_path=f"/mnt/nas/{name}", offload_run_id=self.offload_run, offload_verified_at=ended)
            elif offload == "failed":
                self.catalog.set_backup_file(file_id, offload_state="failed", offload_server_id=REPOSITORY,
                                             offload_error="no route to host", offload_attempted_at=ended)
        self.catalog.finish_backup_run(run, status="DONE", ended_at=ended)
        return run

    # ------------------------------------------------------------- what the collector's SQL answers

    def last_result(self, types: dict[str, float], *, database: str = "PAYDB", at: float) -> list[dict]:
        """``022``'s rows as of ``at`` minutes ago; ``types`` is each type's finish in minutes ago."""
        rows = []
        for kind, minutes in types.items():
            age = minutes - at
            local = (self.ago(minutes) + dt.timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S")
            rows.append({"metric_item": f"{database} / {kind}", "metric_value": str(int(age // 60)),
                         "metric_unit": "hours_since_last_backup", "status": "OK",
                         "message": f"database={database}, recovery_model=FULL, backup_type={kind}, "
                                    f"backup_finish_date={local}, age_minutes={int(age)}, backup_size_mb=10.00, "
                                    f"file=D:\\SQLBK\\{database}.bak"})
        return rows

    @staticmethod
    def placement(database: str = "PAYDB", *, same_drive: bool = True) -> list[dict]:
        """``055``'s rows of one database whose backups msdb staged on D:."""
        return [
            {"metric_item": f"{database} | ROWS", "metric_value": "D:\\", "metric_unit": None, "status": "OK",
             "message": f"D:\\DATA\\{database}.mdf"},
            {"metric_item": f"PLACEMENT | {database}", "metric_value": "same drive" if same_drive else "same host",
             "metric_unit": None, "status": "CRITICAL" if same_drive else "WARNING",
             "message": f"same_drive_as_data={int(same_drive)}, off_host=0, example=D:\\SQLBK\\{database}.bak"}]

    @staticmethod
    def system_ages(hours: int = 1802) -> list[dict]:
        """``005``'s rows of the system databases: aged against their own looser number, WARNING at most."""
        return [{"metric_item": name, "metric_value": str(hours), "metric_unit": "hours", "status": "WARNING",
                 "message": f"Last full/differential backup {hours} hours ago for system database {name}"} for name in ("master", "model", "msdb")]

    # ------------------------------------------------------------- a collect pass

    def collect(self, code: str, rows: list[dict], *, at: float = 0, reader: object = "store") -> list[dict]:
        """``rows`` through the shipped definition of ``code`` - its catalog read and its grader, run as the pass runs
        them - and into the store as collected ``at`` minutes ago."""
        metric = self.definitions[code]
        moment = self.ago(at)

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        with self.monkeypatch.context() as patch:
            patch.setattr(collector, "datetime", Clock)
            patch.setattr(collector, "_STORE_READER", [self.store if reader == "store" else reader])
            if metric.grader is not None:
                prepared = collector._graded(metric, self.target, {"id": code, "kind": "sql"},
                                             lambda answer: (list(answer["rows"]), None))
                answer = {"rows": rows}
                rows, _meta = prepared.interpret({**answer, "then": metric_batch._local(prepared.then(answer))})
        self.runs += 1
        self.store.insert_results(run_id=metric_run(self.store, self.runs), results=[MetricResult(
            target_id=self.target.target_id, server_id=SERVER, ip=IP, db_type=self.engine, db_name="PAYDB", metric_code=code,
            metric_item=row["metric_item"], metric_value=row["metric_value"], metric_unit=row["metric_unit"] or "",
            status=row["status"], importance=5, message=row["message"], collected_at=_text(moment)) for row in rows])
        return rows

    def healthy(self, *, at: float = 0) -> None:
        """The estate's normal day as of a collection ``at`` minutes ago: all of it taken and verified."""
        self.backup("full", at + 3 * DAY)
        self.backup("diff", at + 9 * 60)

    # ------------------------------------------------------------- the readers

    def server_page(self) -> dict:
        out = self.tmp / "pages"
        server_report.build_server_pages(
            sqlite_path=self.path, output_dir=out, stamp="20261222_120000", snapshot_date="2026-12-22", days=7,
            inventory_href="database-inventory.html",
            models=[{"ip": IP, "server_id": SERVER, "role": SERVER, "dbType": self.engine, "platform": self.platform_text,
                     "status": "ok"}])
        return json.loads((out / server_report.series_file_name(SERVER)).read_text(encoding="utf-8"))

    def tile(self) -> dict:
        return next(area for area in self.server_page()["areas"] if area["key"] == "backup")

    def models(self) -> tuple[dict, list[dict]]:
        built = build_inventory_health(sqlite_path=str(self.path), output_dir=self.tmp, days=7)
        inventory = {"servers": [{"server_id": SERVER, "ip": IP, "company_code": "ACME", "databases": [
            {"db_type": self.engine, "service_name": "PAYDB", "server_name": "PAYDB", "database_names": ["PAYDB"]}]}]}
        _merge_overlay(json.loads(Path(built["file"]).read_text(encoding="utf-8")), inventory)
        return inventory_report.build_models(inventory)

    def fleet(self) -> tuple[dict, list[dict]]:
        _scope, models = self.models()
        return models[0]["backup"], inventory_report.build_triage(models)

    def sla(self):
        summary = validate_sla_policies(
            sqlite_path=self.path, window_end=_text(self.now), data_dir=self.data,
            policies=[SlaPolicy(policy_id="ALL_BACKUP_RPO_24H", name="Backup RPO", policy_model="backup_rpo",
                                comparison_operator="<=", target_value=0.0, window_hours=24,
                                target_ids=(self.target.target_id,), metric_codes=(self.code,))])
        [result] = summary.results
        return result

    def telegram(self) -> str:
        metrics_reports.create_backup_health_report(sqlite_path=self.path, days=2, force=True)
        reports = DbaBrainStore(self.path).fetch_reports_for_push(limit=100)
        return str(max(reports, key=lambda report: report["report_id"])["report_text"])

    def everywhere(self) -> dict[str, str]:
        """The verdict each reader gives the server, in one vocabulary."""
        fleet, _cards = self.fleet()
        text = self.telegram()
        return {"server page": self.tile()["status"], "fleet page": fleet["status"],
                "SLA": {"PASSED": "OK", "AT_RISK": "WARNING", "FAILED": "CRITICAL"}.get(self.sla().status, "?"),
                "Telegram": next((status for status, words in (("CRITICAL", "1 policy violated"), ("WARNING", "1 aging"),
                                                               ("OK", "1 compliant")) if f"Servers: {words}" in text), text)}


@pytest.fixture
def estate(tmp_path, monkeypatch):
    return Estate(tmp_path, monkeypatch)


def _same(status: str) -> dict[str, str]:
    return dict.fromkeys(("server page", "fleet page", "SLA", "Telegram"), status)


# ------------------------------------------------------------------------------- what must not be red


def test_a_healthy_log_schedule_read_just_before_the_next_collection_is_green_everywhere(estate):
    """Log backups every 15 minutes: the newest was 14 minutes old when collected, and the page is built as late as
    this metric's interval lets it be. Two hours late it read ``LOG 2h old`` and red."""
    interval = data_sources.load_collection_intervals(data_dir=estate.data)["BACKUP_LAST_RESULT"] / 60
    at = interval - 1
    estate.healthy(at=at)
    estate.backup("log", at + 14)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": at + 3 * DAY, "DIFF": at + 9 * 60, "LOG": at + 14},
                                                            at=at), at=at)

    assert estate.everywhere() == _same("OK")
    tile = estate.tile()
    assert REPOSITORY in tile["detail"], "the tile says where the copies are"
    assert f"newest LOG {int(at + 14)} min ago" in tile["detail"], "in minutes, as of the page"


def test_the_shipped_interval_reads_the_ages_twice_within_the_limit_they_are_judged_by(estate):
    interval = data_sources.load_collection_intervals(data_dir=estate.data)["BACKUP_LAST_RESULT"]
    assert 2 * interval <= POLICY["defaults"]["types"]["LOG"]["warn_hours"] * 3600


def test_backups_staged_beside_the_data_and_verified_off_the_host_are_no_finding_and_say_where_they_are(estate):
    estate.healthy()
    estate.backup("log", 20)
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement())

    [row] = [r for r in estate.server_page()["problems"] or [] if r.get("code") == "STORAGE_FILE_PLACEMENT"] or [None]
    assert row is None, row
    [stored] = _stored(estate, "PLACEMENT | PAYDB")
    assert stored["status"] == "OK" and stored["metric_value"] == "off host"
    assert f"staged on D:, kept on {REPOSITORY}" in stored["message"]


def test_the_sql_and_the_catalog_look_back_over_the_same_days(estate):
    """The SQL names the paths of its ``recent_days`` and the catalog hands over the copies of its own window: a path
    older than the catalog looks back would read as a backup nobody copied."""
    definitions = json.loads((estate.data / "metric_definitions.json").read_text(encoding="utf-8"))
    [metric] = [m for m in definitions["metrics"] if m["metric_code"] == "STORAGE_FILE_PLACEMENT"]
    [variant] = [v for v in metric["variants"] if v["db_type"] == "sqlserver"]
    assert variant["sql_settings"]["recent_days"] * 86400 == metric["store_reads"]["max_age_seconds"]


def test_a_source_already_released_from_the_server_is_judged_by_its_copy(estate):
    """An entry that deletes its source once verified leaves msdb a path that is gone; the copy is the backup."""
    estate.backup("full", 3 * DAY, state="pruned")
    estate.backup("diff", 9 * 60, state="pruned")
    estate.backup("log", 20, state="pruned")
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 20}, at=0))
    assert estate.everywhere() == _same("OK")


def test_a_backup_still_on_its_way_to_the_repository_is_not_a_failure(estate):
    estate.healthy()
    estate.backup("log", 20)
    estate.backup("log", 5, offload="pending")
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 5}, at=0))
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement())

    assert estate.everywhere() == _same("OK")
    [stored] = _stored(estate, "PLACEMENT | PAYDB")
    assert stored["status"] == "OK" and "1 still being copied" in stored["message"]


def test_the_system_databases_warn_at_most(estate):
    estate.healthy()
    estate.backup("log", 20)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 20}, at=0))
    estate.collect("BACKUP_AGE", estate.system_ages())

    tile = estate.tile()
    fleet, cards = estate.fleet()
    assert tile["status"] == fleet["status"] == "WARNING"
    assert "master" in tile["detail"] and "75d old" in tile["detail"]
    assert not [card for card in cards if "Backup policy violated" in card["title"]]


# ------------------------------------------------------------------------------- what must be red


def test_log_backups_that_stopped_are_red_everywhere(estate):
    """Three hours without a log backup, collected on time: every reader says so, in the same words."""
    estate.healthy()
    estate.backup("log", 181)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 181}, at=0))

    assert estate.everywhere() == _same("CRITICAL")
    assert "LOG 3h old" in estate.tile()["detail"] and "LOG: 3h old" in estate.sla().reason
    assert [card for card in estate.fleet()[1] if "Backup policy violated" in card["title"]]


def test_a_backup_a_few_minutes_past_its_limit_is_past_it(estate):
    """121 minutes is over two hours; as whole hours it was exactly the limit, and 119 was called the same."""
    estate.healthy()
    estate.backup("log", 119)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 119}, at=0), at=0)
    assert estate.tile()["status"] == "WARNING"
    estate.now += dt.timedelta(minutes=2)
    assert estate.sla().status == "FAILED"


@pytest.mark.parametrize("copied_before", [True, False])
def test_an_offload_that_failed_is_red_everywhere(estate, copied_before):
    """The backup is fresh and on its server; the copy that was to survive the server is not there."""
    if copied_before:
        estate.healthy()
        estate.backup("log", 20)
    else:
        estate.backup("full", 3 * DAY, offload="failed")
        estate.backup("diff", 9 * 60, offload="failed")
    estate.backup("log", 5, offload="failed")
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 5}, at=0))
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement())

    assert estate.everywhere() == _same("CRITICAL")
    assert f"its copy to {REPOSITORY} failed" in estate.tile()["detail"]
    [stored] = _stored(estate, "PLACEMENT | PAYDB")
    assert (stored["status"], stored["metric_value"]) == ("CRITICAL", "same drive")
    assert "offload=failed" in stored["message"]


def test_an_older_failure_is_not_hidden_by_the_copies_that_came_after_it(estate):
    """A log chain with one file missing restores to that file and no further."""
    estate.healthy()
    estate.backup("log", 65, offload="failed")
    for minutes in (50, 35, 20, 5):
        estate.backup("log", minutes)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 5}, at=0))
    assert estate.everywhere() == _same("CRITICAL")


def test_backups_never_verified_are_red_once_they_are_older_than_the_limit(estate):
    """The offload never ran: no failure was ever written, and no copy exists either."""
    estate.healthy()
    for minutes in (185, 125, 65, 5):
        estate.backup("log", minutes, offload="pending")
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 5}, at=0))
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement())
    assert estate.everywhere() == _same("CRITICAL")
    assert "3h without a verified copy" in estate.tile()["detail"]


def test_the_hours_without_any_verified_copy_count_though_the_newest_backup_just_ended(estate):
    """Log backups had stopped and one ran five minutes ago: until its copy is whole, the repository is three hours
    behind - the age of the backup on the server is not the age of what a lost server is restored from."""
    estate.healthy()
    estate.backup("log", 185)
    estate.backup("log", 5, offload="pending")
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 5}, at=0))
    assert estate.everywhere() == _same("CRITICAL")
    assert "LOG 3h without a verified copy" in estate.tile()["detail"]


def test_a_copy_that_waits_longer_than_a_copy_takes_leaves_the_placement_red(estate):
    estate.healthy()
    estate.backup("diff", 6 * 60, offload="pending")
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement())
    [stored] = _stored(estate, "PLACEMENT | PAYDB")
    assert (stored["status"], stored["metric_value"]) == ("CRITICAL", "same drive")
    assert "offload=pending" in stored["message"]


# ------------------------------------------------------------------------------- what dbabrain does not back up


def test_a_database_backed_up_by_its_own_job_is_judged_by_msdb(estate):
    """No row of the catalog: the server's own history decides, its age and its paths both."""
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 20}, at=0))
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement())
    assert estate.everywhere() == _same("OK")
    assert REPOSITORY not in estate.tile()["detail"], "no copy is claimed"
    [stored] = _stored(estate, "PLACEMENT | PAYDB")
    assert stored["status"] == "CRITICAL" and stored["metric_value"] == "same drive"


def test_an_entry_that_does_not_offload_is_not_a_failed_offload(estate):
    estate.backup("full", 3 * DAY, offload=None)
    estate.backup("diff", 9 * 60, offload=None)
    estate.backup("log", 20, offload=None)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 20}, at=0))
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement(same_drive=False))
    assert estate.everywhere() == _same("OK")
    [stored] = _stored(estate, "PLACEMENT | PAYDB")
    assert (stored["status"], stored["metric_value"]) == ("WARNING", "same host")
    assert "offload=not_configured" in stored["message"]


# ------------------------------------------------------------------------------- what is not known


def test_evidence_older_than_its_interval_is_said_as_old_evidence_and_never_as_an_old_backup(estate):
    """The collector stopped five hours ago. Whether the log backups did is not known."""
    at = 300
    estate.healthy(at=at)
    estate.backup("log", at + 10)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": at + 3 * DAY, "DIFF": at + 9 * 60, "LOG": at + 10},
                                                            at=at), at=at)
    assert estate.everywhere() == _same("WARNING")
    for said in (estate.tile()["detail"], estate.sla().reason, estate.telegram()):
        assert "not read again for 5h" in said and "LOG 5h old" not in said and "newest LOG" not in said


def test_one_ordinary_late_pass_is_not_late_evidence(estate):
    """The allowance is stated: an interval and nearly half another since the reading is a pass that ran late."""
    interval = data_sources.load_collection_intervals(data_dir=estate.data)["BACKUP_LAST_RESULT"] / 60
    allowed = POLICY["evidence_late_after_intervals"] * interval
    for since, expected in ((allowed + 1, "WARNING"), (allowed - 1, "OK")):
        estate.healthy(at=since)
        estate.backup("log", since + 1)
        estate.collect("BACKUP_LAST_RESULT", estate.last_result(
            {"FULL": since + 3 * DAY, "DIFF": since + 9 * 60, "LOG": since + 1}, at=since), at=since)
        assert estate.tile()["status"] == expected, f"{since} minutes since the reading"


#: Two servers of this estate on 2026-12-22, whose log backups had stopped long before: days since the newest LOG,
#: and since the newest data backup. Nobody's backup entry holds them, so msdb is the evidence.
STOPPED = {"ACME-AX-TEST": (267, 0.6), "ACME-AX-OLD": (369, 2.0)}


@pytest.mark.parametrize("log_days,data_days", STOPPED.values(), ids=STOPPED)
def test_a_true_red_stays_red_while_its_collector_is_down_and_only_a_reading_clears_it(estate, log_days, data_days):
    """Held to a WARNING, both turned yellow the first time a collection was missed (the before/after of 2026-12-22)."""
    def read(at: float, log: float) -> None:
        estate.collect("BACKUP_LAST_RESULT", estate.last_result(
            {"FULL": at + data_days * DAY, "LOG": log}, at=at), at=at)

    read(300, 300 + log_days * DAY)
    assert estate.everywhere() == _same("CRITICAL")
    detail, reason = estate.tile()["detail"], estate.sla().reason
    assert f"LOG {log_days}d old when read" in detail and "not read again for 5h" in detail
    assert f"LOG: {log_days}d old" in reason and "when read 5h ago" in reason
    assert [card for card in estate.fleet()[1] if "Backup policy violated" in card["title"]]

    read(20, 20 + log_days * DAY)
    assert estate.everywhere() == _same("CRITICAL"), "read again, and still red"
    assert "when read" not in estate.tile()["detail"]

    read(10, 25)
    if data_days < 1:
        assert estate.everywhere() == _same("OK"), "read again, and the log backups are back"
    else:
        assert "LOG" not in estate.tile()["detail"], "the log backups are back; the FULL is late all the same"


def test_a_database_never_backed_up_stays_red_on_old_evidence(estate):
    """*Never* is a reading as well: it was true five hours ago, and it is said as of then."""
    estate.collect("BACKUP_LAST_RESULT", [{
        "metric_item": "PAYDB / UNKNOWN", "metric_value": "-1", "metric_unit": "hours_since_last_backup", "status": "OK",
        "message": "database=PAYDB, recovery_model=FULL, backup_type=UNKNOWN, backup_finish_date=NULL"}], at=300)
    assert estate.everywhere() == _same("CRITICAL")
    detail = estate.tile()["detail"]
    assert "no FULL backup on record when read" in detail and "not read again for 5h" in detail


def test_system_databases_not_read_again_are_no_worse_than_their_cap(estate):
    estate.healthy()
    estate.backup("log", 20)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 20}, at=0))
    estate.collect("BACKUP_AGE", estate.system_ages(), at=300)
    tile = estate.tile()
    assert tile["status"] == "WARNING" and "75d old when read" in tile["detail"]


class _DeadStore:
    @staticmethod
    def fetch_catalog_reads(**_kwargs):
        raise OSError("no route to the store")


def test_a_catalog_that_cannot_be_read_is_said_and_nothing_is_graded_as_if_it_had_been(estate):
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 20}, at=0),
                   reader=_DeadStore())
    estate.collect("STORAGE_FILE_PLACEMENT", estate.placement(), reader=_DeadStore())
    assert estate.everywhere() == _same("WARNING")
    assert "catalog could not be read" in estate.tile()["detail"]
    [stored] = _stored(estate, "PLACEMENT | PAYDB")
    assert stored["status"] == "CRITICAL" and "catalog_state=store_error" in stored["message"]


@pytest.mark.parametrize("missing", sorted(set(POLICY) - {"defaults"}))
def test_a_policy_that_does_not_state_what_a_verdict_may_rest_on_is_refused_by_the_fields_name(estate, missing):
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 50}, at=30), at=30)
    estate.policy({key: value for key, value in POLICY.items() if key != missing})
    with pytest.raises(errors.InvalidConfig, match=missing):
        estate.server_page()


def _stored(estate: Estate, item: str) -> list[dict]:
    rows = estate.store.fetch_health_metrics(codes=["STORAGE_FILE_PLACEMENT"], days=2)
    return [row for row in rows if row["metric_item"] == item]


# ------------------------------------------------------------------------------- what no backup is asked of

#: An override that asks no backup: every requirement the defaults make is off.
ASKS_NONE = {"data_backup": {"required": False},
             "types": {"FULL": {"required": False}, "LOG": {"required_for_recovery_models": []}}}


def _asking_none_of(**named) -> dict:
    return {**POLICY, "overrides": [{**named, **ASKS_NONE, "note": "a test server: nothing on it is kept"}]}


def _ages(**hours) -> list[dict]:
    """``005``'s rows as its SQL grades them by its own hours: a database never backed up has no value."""
    return [{"metric_item": name, "metric_value": None if age is None else str(age), "metric_unit": "hours",
             "status": "WARNING" if age is None else "CRITICAL",
             "message": (f"No full or differential backup found for database {name}." if age is None
                         else f"Last full/differential backup {age} hours ago for database {name}.")}
            for name, age in hours.items()]


def _never_kept(estate) -> None:
    """A test server as the estate has them: one database months old, one never backed up, system ones old - and
    collected often enough for the page to hold it as a history, not one sample."""
    for minutes in (120, 60, 0):
        estate.collect("BACKUP_AGE", [*_ages(PAYDB=4100, APP=None), *estate.system_ages()], at=minutes)


def _backup_problems(page: dict) -> list[dict]:
    return [problem for problem in page["problems"] or [] if str(problem.get("code")).startswith("BACKUP_")]


def test_a_server_no_backup_is_asked_of_says_so_on_every_reader_and_is_red_on_none(estate):
    estate.policy(_asking_none_of(server_id=SERVER))
    _never_kept(estate)

    page = estate.server_page()
    tile = next(area for area in page["areas"] if area["key"] == "backup")
    assert (tile["status"], tile["value"]) == ("NOT_REQUIRED", "not required")
    assert tile["detail"] == "no backup is asked of its 5 database(s) (data/backup_policy.json)"
    fleet, cards = estate.fleet()
    assert (fleet["status"], fleet["cov"]) == ("NOT_REQUIRED", "Not required")
    assert not [card for card in cards if "ackup" in card["title"]]
    sla = estate.sla()
    assert (sla.status, sla.required, sla.compliant, sla.bad_count) == ("NOT_CONFIGURED", False, None, 0)
    assert "no backup is asked" in sla.reason
    text = estate.telegram()
    assert "Servers: 1 not required" in text and "Databases: 0 of 0 within policy" in text and SERVER not in text


def test_the_collectors_own_grade_does_not_keep_the_server_red_beside_it(estate):
    """``BACKUP_AGE`` is graded by its SQL's hours, which know no policy: the tile was off, and the same database stood
    CRITICAL in the problem list, the timeline and the fleet's status."""
    estate.policy(_asking_none_of(server_id=SERVER))
    _never_kept(estate)

    page = estate.server_page()
    assert _backup_problems(page) == []
    assert [incident for incident in page["timeline"] or [] if incident["item"] == "PAYDB"] == []
    assert page["health"]["status"] == "HEALTHY"
    [overlay] = json.loads(Path(build_inventory_health(sqlite_path=str(estate.path), output_dir=estate.tmp, days=7)[
        "file"]).read_text(encoding="utf-8"))["servers"]
    assert overlay["metric_severity"]["worst"] == "OK" and overlay["metric_severity"]["critical_codes"] == []
    assert overlay["metric_problems"] == []
    [database] = [row for row in overlay["backup_by_database"] if row["database_name"] == "PAYDB"]
    assert (database["status"], database["full_age_hours"]) == ("NOT_REQUIRED", 4100), "its age is still shown"


def test_the_same_server_is_red_while_only_another_one_is_let_off(estate):
    """The counterweight: switching one server off must not reach its neighbour."""
    estate.policy(_asking_none_of(server_id="ACME-192-0-2-251"))
    _never_kept(estate)

    page = estate.server_page()
    assert next(area for area in page["areas"] if area["key"] == "backup")["status"] == "CRITICAL"
    assert page["health"]["findings"][0]["severity"] == "CRITICAL"
    assert estate.fleet()[0]["status"] == "CRITICAL"
    assert (estate.sla().status, estate.sla().required) == ("NO_DATA", True), "a missing backup row still counts there"


def test_system_databases_let_off_on_every_server_leave_the_operators_own_judged(estate):
    """The operator, 2026-12-22: *the system databases are not required to be backed up* - 5/8 and a WARNING stood on a
    server whose five databases were all kept on the repository."""
    estate.policy({**POLICY, "overrides": [{"database_name": name, **ASKS_NONE} for name in ("master", "model", "msdb")]})
    estate.healthy()
    estate.backup("log", 12)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 12}, at=0))
    for minutes in (120, 60, 0):
        estate.collect("BACKUP_AGE", estate.system_ages(), at=minutes)

    page = estate.server_page()
    tile = next(area for area in page["areas"] if area["key"] == "backup")
    assert (tile["status"], tile["value"]) == ("OK", "1/1 compliant")
    assert "3 database(s) no backup is asked of" in tile["detail"] and REPOSITORY in tile["detail"]
    assert _backup_problems(page) == []
    assert estate.fleet()[0]["status"] == "OK" and estate.sla().status == "PASSED"


def test_asking_for_backups_again_brings_the_red_back(estate):
    _never_kept(estate)
    estate.policy(_asking_none_of(server_id=SERVER))
    assert estate.tile()["status"] == "NOT_REQUIRED"
    estate.policy(POLICY)
    assert estate.tile()["status"] == "CRITICAL"


def test_one_database_let_off_leaves_the_others_judged_and_counted(estate):
    estate.policy(_asking_none_of(server_id=SERVER, database_name="APP"))
    estate.healthy()
    estate.backup("log", 20)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 20}, at=0))
    estate.collect("BACKUP_AGE", _ages(APP=None))

    page = estate.server_page()
    tile = next(area for area in page["areas"] if area["key"] == "backup")
    assert (tile["status"], tile["value"]) == ("OK", "1/1 compliant")
    assert "1 database(s) no backup is asked of" in tile["detail"]
    assert _backup_problems(page) == []
    assert estate.sla().status == "PASSED" and estate.sla().total_count == 1


def test_a_server_let_off_that_is_backed_up_all_the_same_is_not_called_compliant(estate):
    estate.policy(_asking_none_of(server_id=SERVER))
    estate.healthy()
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 9 * 60}, at=0))

    tile = estate.tile()
    assert (tile["status"], tile["value"]) == ("NOT_REQUIRED", "not required")
    assert REPOSITORY in tile["detail"], "where its copies are is still said"
    sla = estate.sla()
    assert (sla.status, sla.required, sla.compliant) == ("NOT_CONFIGURED", False, None), "nothing was asked, so nothing met"


def test_a_copy_dbabrain_was_to_make_and_did_not_is_said_though_none_is_asked(estate):
    estate.policy(_asking_none_of(server_id=SERVER))
    estate.backup("full", 60, offload="failed")
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 60}, at=0))

    assert estate.tile()["status"] == "CRITICAL" and estate.sla().status == "FAILED"


def test_a_damaged_file_of_a_server_let_off_is_still_red():
    """A file somebody keeps and cannot restore is a finding whoever asked for it."""
    from dbabrain.lib import backup_policy
    from dbabrain.reports.server_health import _backup_area_state

    judged = backup_policy.evaluate_backup_policy(
        [{"metric_code": "BACKUP_AGE", "metric_item": "PAYDB", "metric_value": "4100", "status": "CRITICAL",
          "message": "", "collected_at": "2026-12-22T03:00:00Z"}],
        server_id=SERVER, policy=_asking_none_of(server_id=SERVER), intervals={"BACKUP_AGE": 1800})
    assert judged["summary"]["status"] == "NOT_REQUIRED"
    tile = _backup_area_state(judged, damaged=[{"file": "PAYDB.bak", "type": "FULL", "database": "PAYDB",
                                               "at": "2026-12-22T03:00:00Z", "why": "gone"}])

    assert tile["status"] == "CRITICAL" and tile["detail"].endswith("policy: no backup asked")


def test_evidence_not_read_again_says_nothing_of_a_server_let_off(estate):
    estate.policy(_asking_none_of(server_id=SERVER))
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 9 * DAY}, at=2 * DAY), at=2 * DAY)

    tile = estate.tile()
    assert tile["status"] == "NOT_REQUIRED" and "not read again" not in tile["detail"]


def test_other_findings_of_a_server_let_off_are_counted_as_before():
    """Only the backup ages leave the server's severity: the policy grades those (2.7.0.51)."""
    from dbabrain.reports.inventory_health import leave_to_the_policy

    rows = [{"metric_code": "BACKUP_AGE", "metric_item": "PAYDB", "status": "CRITICAL"},
            {"metric_code": "BACKUP_AGE", "metric_item": "NOT_READ_BY_THE_POLICY", "status": "WARNING"},
            {"metric_code": "OS_DISK_USAGE", "metric_item": "C:", "status": "CRITICAL"}]
    asked = {"state": "NOT_REQUIRED", "warn_hours": None, "critical_hours": None}
    kept = leave_to_the_policy(rows, {"summary": {"configured": True}, "excluded": [], "databases": [
        {"database": "PAYDB", "status": "NOT_REQUIRED", "types": {"FULL": asked}}]})

    assert [row["metric_item"] for row in kept] == ["NOT_READ_BY_THE_POLICY", "C:"]


def test_the_restore_page_misses_no_backup_of_a_database_none_is_asked_of():
    from dbabrain.lib import backup_policy
    from dbabrain.reports.backup_catalog_sections import build_instances
    from dbabrain.reports.backup_restore_report import not_backed_up

    rows = [{"metric_code": "BACKUP_AGE", "metric_item": "PAYDB", "metric_value": None, "status": "WARNING", "message": ""}]
    policy, servers = _asking_none_of(server_id=SERVER), (SERVER, "ACME-192-0-2-251")
    judged = {server: backup_policy.evaluate_backup_policy(rows, server_id=server, policy=policy, now=dt.datetime(2026, 12, 22))
              for server in servers}
    off, on = build_instances([], judged=judged, proofs=[], records={server.lower(): {} for server in servers})

    assert (off["server_id"], not_backed_up(off)) == (SERVER, ([], [])), "read, and none of it missing"
    assert not_backed_up(on) == (["PAYDB"], [])


def test_the_restore_page_holds_no_recovery_point_against_a_database_none_is_asked_of():
    from dbabrain.lib import backup_policy

    limits = {"server_id": SERVER, "database": "PAYDB", "has_log": True}
    assert backup_policy.rpo_limits(POLICY, **limits) == (1.5, 2)
    assert backup_policy.rpo_limits(_asking_none_of(server_id=SERVER), **limits) == (None, None)


def test_no_policy_at_all_is_not_a_server_let_off():
    from dbabrain.lib import backup_policy

    assert backup_policy.is_asked({}, server_id=SERVER, database="PAYDB"), "nobody said so"
    assert not backup_policy.is_asked(_asking_none_of(server_id=SERVER), server_id=SERVER.lower(), database="PAYDB")


# ------------------------------------------------------------------------- a damaged file, from the catalog's rows

def _place(estate, run: int, first: int | None, last: int | None, *, damaged: bool = False) -> str:
    """Give the one file of ``run`` its LSNs as the source records them, and mark it damaged as the scrub does."""
    [row] = [row for row in estate.catalog.position_rows(server_id=SERVER, engine="sqlserver")[0]
             if row["backup_run_id"] == run]
    if first is not None:
        estate.catalog.fill_chain_coordinates(row["file_id"], {
            "chain_first": str(first), "chain_last": str(last), "chain_checkpoint": str(first), "chain_base": "100",
            "chain_diff_base": "100" if row["file_type"] == "DIFF" else None})
    if damaged:
        estate.catalog.mark_damaged(row["file_id"], why="Data error (cyclic redundancy check).",
                                    at=_text(estate.ago(1)))
    return row["file_name"]


def _damage(estate, first: int | None, last: int | None) -> str:
    """A server in order but for one log on a bad block, with a differential taken after it - the estate's case. The
    full ends where the log begins and the next log begins where it ends, as SQL Server writes them."""
    _place(estate, estate.backup("full", 3 * DAY), 100, first or 200)
    name = _place(estate, estate.backup("log", 120, offload=None), first, last, damaged=True)
    _place(estate, estate.backup("diff", 60), last or 300, 400)
    _place(estate, estate.backup("log", 20), last or 300, 500)
    estate.collect("BACKUP_LAST_RESULT", estate.last_result({"FULL": 3 * DAY, "DIFF": 60, "LOG": 20}, at=0))
    return name


def _restores_to(estate, minutes: float) -> bool:
    """Whether the restore's own plan takes a chain to a moment ``minutes`` ago (``position_chain.choose``)."""
    from dbabrain.lib.restore import position_chain
    from dbabrain.lib.restore.moment import parse_moment

    rows, runs = estate.catalog.position_rows(server_id=SERVER, engine="sqlserver")
    try:
        position_chain.choose("sqlserver", rows, runs, moment=parse_moment(_text(estate.ago(minutes))),
                              server_id=SERVER, root="D:\\SQLBK")
    except position_chain.ChainRefused:
        return False
    return True


def _damaged_cards(cards: list[dict]) -> list[dict]:
    return [card for card in cards if "damaged" in card["title"]]


def test_a_damaged_log_that_held_no_change_is_red_on_neither_page(estate):
    """2026-12-22: the catalog held the log's LSNs, first and last the same, and both pages said *has no LSN in the
    catalog* over a CRITICAL - the read of the damaged files left the columns out, and its tests made their own rows."""
    _damage(estate, 300, 300)

    assert (estate.tile()["status"], estate.tile()["value"]) == ("OK", "1/1 compliant")
    assert _damaged_cards(estate.fleet()[1]) == []
    assert _restores_to(estate, 90) and _restores_to(estate, 30), "and the restore says the same: nothing is lost"


def test_a_damaged_log_that_held_changes_says_the_same_broken_window_on_both_pages(estate):
    name = _damage(estate, 200, 300)

    tile = estate.tile()
    [card] = _damaged_cards(estate.fleet()[1])
    assert (tile["status"], tile["value"], card["sev"]) == ("CRITICAL", "1 damaged", "crit")
    said = f"the LOG chain of PAYDB is BROKEN at {name}: no point in time from "
    for text in (tile["detail"], card["body"]):
        assert said in text and "the next full or differential, starts it again" in text
        assert "no LSN" not in text
    assert not _restores_to(estate, 90), "inside the window the pages say is broken"
    assert _restores_to(estate, 30), "after the differential that starts it again"


def test_a_damaged_log_the_catalog_holds_no_lsn_of_says_so_on_both_pages(estate):
    name = _damage(estate, None, None)

    tile = estate.tile()
    [card] = _damaged_cards(estate.fleet()[1])
    assert tile["status"] == "CRITICAL"
    for text in (tile["detail"], card["body"]):
        assert f"{name} has no LSN in the catalog" in text


def test_a_catalog_that_fails_is_never_shown_as_no_damaged_file(estate, monkeypatch):
    """The fleet page answered a failed read with *none*, and every server read whole."""
    from dbabrain.db.backup_catalog import BackupCatalogStore

    _damage(estate, 200, 300)

    def broken(*_args, **_kwargs):
        raise RuntimeError("the catalog did not answer")

    monkeypatch.setattr(BackupCatalogStore, "damaged_files", broken)
    with pytest.raises(RuntimeError, match="did not answer"):
        estate.fleet()
    with pytest.raises(RuntimeError, match="did not answer"):
        estate.server_page()


def test_a_row_read_without_its_chain_columns_is_refused_and_never_read_as_having_none():
    from dbabrain.lib import chain_coordinates, errors

    with pytest.raises(errors.OperationFailed, match="was read without its chain columns"):
        chain_coordinates.of({"file_id": 7, "file_name": "PAYDB_LOG_7.trn"})
    assert chain_coordinates.of({"file_id": 7, "chain_first": None}).first is None, "read, and the catalog holds none"
