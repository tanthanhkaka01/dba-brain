"""One made-up estate and its published report folder, as a node writes it: what the tests of the pages as a whole share.

The tests of the shared head and of the blocks drew a page from empty arguments, or put the head into three lines of
HTML of their own. The pages a person opens are written by three builders one after another - the inventory workflow, the
index reports, the SLA run - from the rows of a store, and each reads the folder for what the ones before it left there.
So the folder here is made by those builders, over a store of rows: three servers of three kinds, and one pass after
another, because what a page offers and says depends on the passes before it.

The folders are made once a process and read by every test; nothing writes into them afterwards.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from conftest import metric_run, shipped_config, whole

from dbabrain.db import DbaBrainStore, lockdown_store, restart_notice
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.metric_results import MetricResult
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib import data_sources, report_pages
from dbabrain.reports import index_report, inventory_summary, server_report
from dbabrain.sla import publish
from dbabrain.sla.models import SlaPolicyResult, SlaValidationSummary

UTC = dt.timezone.utc
SQL, PG, HOST = "ACME-192-0-2-10", "ACME-192-0-2-20", "ACME-192-0-2-30-HOST"
ENGINES = {SQL: "sqlserver", PG: "postgresql", HOST: "host"}
ADDRESS = {SQL: "192.0.2.10", PG: "192.0.2.20", HOST: "192.0.2.30"}
SYSTEMS = {SQL: "ERP", PG: "ERP", HOST: "Files"}
#: A database whose name is markup: it runs in a page that prints it as it is.
HOSTILE = '<img src=x onerror="window.__ran=1">'
#: Why the lockdown of the estate is on: words a page must print and not read as markup.
LOCKED_WHY = "two files gone <from> D: & E:"

#: The six reports, by the file a reader opens, and the two other pages of the folder.
REPORTS = tuple(page.file for page in report_pages.reports())
LANDING = "index.html"
DETAIL = index_report.html_file_name(SQL)
PAGES = (*REPORTS, LANDING, DETAIL)
#: Each page by its code in ``lib.report_pages``: a server's own index page is one of the kind.
CODES = {**{page.file: page.code for page in report_pages.PAGES}, DETAIL: "index_usage"}


def text(moment: dt.datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Node:
    """A store with the rows of three servers, the node's ``data/``, and the three runs that publish."""

    def __init__(self, folder: Path, monkeypatch, *, collected: bool = True) -> None:
        self.folder, self.monkeypatch = folder, monkeypatch
        self.now = dt.datetime.now(UTC).replace(microsecond=0)
        self.stamp = self.now.strftime("%Y%m%d_%H%M%S")
        self.path, self.data = folder / "store.sqlite", folder / "data"
        self.data.mkdir(parents=True)
        self._configuration()
        DbaBrainStore(self.path).initialize()
        self.store, self.catalog = MetricStore(self.path), BackupCatalogStore(self.path)
        self.catalog.initialize()
        self.collected = collected
        if collected:
            self._rows()
            self._backups()

    def ago(self, minutes: float) -> dt.datetime:
        return self.now - dt.timedelta(minutes=minutes)

    # ------------------------------------------------------------------ what the node is told
    def _configuration(self) -> None:
        records = [whole("db_instance", {
            "server_id": server, "db_type": ENGINES[server], "service_name": "" if server == HOST else "APP", "ip": ADDRESS[server],
            "active": True, "system": SYSTEMS[server], "metrics": {"enabled": True}}) for server in ENGINES]
        (self.data / "db_instances.json").write_text(json.dumps({"db_instances": records}), encoding="utf-8")
        for name in ("metric_definitions.json", "reports_config.json", "backup_policy.json"):
            (self.data / name).write_bytes(shipped_config(name).read_bytes())
        (self.data / "restore_drill_policy.json").write_text(json.dumps({"restore_drill_policy": {
            "defaults": {"max_age_hours": 168, "never_drilled_status": "WARNING"}}}), encoding="utf-8")
        self.monkeypatch.setattr(data_sources, "DEFAULT_DATA_DIR", self.data)
        self.monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
        self.monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [])
        self.monkeypatch.setattr(lockdown_store, "_NOTICE", [])

    # ------------------------------------------------------------------ what its collectors wrote
    def _rows(self) -> None:
        rows: list[MetricResult] = []

        def add(server: str, code: str, item: str, value: object, unit: str = "", *, status: str = "OK", message: str = "",
                at: float = 0) -> None:
            rows.append(MetricResult(
                target_id=f"{server}/{ENGINES[server]}/APP", server_id=server, ip=ADDRESS[server], db_type=ENGINES[server],
                db_name="" if server == HOST else "APP", metric_code=code, metric_item=item, metric_value=str(value),
                metric_unit=unit, status=status, importance=5, message=message, collected_at=text(self.ago(at))))

        for server in ENGINES:
            for hour in range(12):
                add(server, "OS_CPU_USAGE", "cpu_usage", 20 + hour, "percent", at=60 * hour)
                add(server, "OS_MEMORY_USAGE", "memory_usage", 50 + hour, "percent", at=60 * hour)
                add(server, "OS_DISK_USAGE", "C:" if server == SQL else "/", 60 + hour / 10, "percent", at=60 * hour,
                    message=f"total_gb=100, free_gb={40 - hour / 10:.1f}, free_percent={40 - hour / 10:.1f}")
        for hour in range(12):
            add(SQL, "PAGE_LIFE_EXPECTANCY", "page_life_expectancy", 9000 + hour, "seconds", at=60 * hour)
            add(SQL, "INSTANCE_CONNECTIONS", "active_sessions", 12 + hour, "sessions", at=60 * hour)
        for database in ("SALES", "HR", HOSTILE):
            add(SQL, "DATABASE_STATUS", database, "ONLINE", message="state=ONLINE")
            add(SQL, "DATABASE_CONFIG", database, "FULL", message="compatibility_level=150, page_verify=CHECKSUM")
        add(HOST, "OS_DISK_USAGE", "/data", 97, "percent", status="CRITICAL", message="total_gb=100, free_gb=3, free_percent=3")
        for database, minutes in (("SALES", 1800), ("HR", 1800)):
            for kind, age in (("FULL", minutes), ("DIFF", 360), ("LOG", 60)):
                add(SQL, "BACKUP_LAST_RESULT", f"{database} / {kind}", age // 60, "hours_since_last_backup",
                    message=f"database={database}, recovery_model=FULL, backup_type={kind}, backup_finish_date="
                            f"{self.ago(age):%Y-%m-%d %H:%M:%S}, age_minutes={age}, backup_size_mb=10.00, file=D:\\SQLBK\\{database}.bak")
        for server in (SQL, PG):
            add(server, "MAINTENANCE_INDEX_USAGE", "index_usage :: summary", 0, "summary",
                message="indexes_total=3, used=1, uptime_days=90", at=30)
            for name, state in (("IX_used", "USED: type_desc=NONCLUSTERED, user_seeks=5"),
                                ("IX_never_read", "UNUSED: type_desc=NONCLUSTERED, user_seeks=0, user_updates=9")):
                add(server, "MAINTENANCE_INDEX_USAGE", f"APP.dbo.Orders.{name}", 0, "user_updates", message=state, at=30)
        add(SQL, "OS_EVENTLOG_CRITICAL", "System", 19, "events", at=60,
            message="top=event_id=1058 count=19 text=\\\\files.example.com\\SysVol\\files.example.com\\Policies\\{00000000-1111-2222-3333-444444444444}\\gpt.ini")
        down, up = text(self.ago(125)), text(self.ago(120))
        add(SQL, "HOST_RESTART", f"restart:{up}", 300, "event", status="CRITICAL", at=1,
            message=f"kind=host; down={down}; up={up}; down_seconds=300; shutdown=clean; by=svchost.exe (HOST-A); "
                    "user=SYSTEM; reason=Service pack (Planned); type=restart")
        self.store.insert_results(run_id=metric_run(self.store, 1), results=rows)

    # ------------------------------------------------------------------ what its backups recorded
    def _backups(self) -> None:
        for level, kind, hours in (("full", "FULL", 30), ("diff", "DIFF", 6), ("log", "LOG", 1)):
            ended = text(self.ago(60 * hours))
            run = self.catalog.start_backup_run(backup_id=f"ACME_{kind}", server_id=SQL, engine="sqlserver", level=level,
                                                started_at=text(self.ago(60 * hours + 1)))
            for database in ("SALES", "HR"):
                self.catalog.record_backup_file(
                    server_id=SQL, backup_id=f"ACME_{kind}", backup_run_id=run, database_name=database, engine="sqlserver",
                    file_name=f"{database}_{level}.bak", file_type=kind, file_path=f"D:\\SQLBK\\{database}_{level}.bak",
                    checksum_after_backup="a" * 64, verdict="ok", size_bytes=10_485_760, backup_ended_at=ended, on_disk=1)
            self.catalog.finish_backup_run(run, status="DONE", ended_at=ended)
        started, ended = text(self.ago(300)), text(self.ago(290))
        full = next(row for row in self.catalog.server_backup_files(SQL) if row["file_name"] == "SALES_full.bak")
        drill = self.catalog.start_restore_run(action="restore", restore_id="DRILL", source_server_id=SQL, target_server_id="ACME-LAB",
                                               copy_max_retry=3, started_at=started, phase="copying")
        self.catalog.add_run_file(
            restore_run_id=drill, file_id=full["file_id"], source_server_id=SQL, target_server_id="ACME-LAB", copy_max_retry=3,
            file_name=full["file_name"], file_type="FULL", source_path="/b/x", target_path="/r/x", verdict="copied",
            checksum_after_backup="a" * 64, checksum_source_before_copy="a" * 64, checksum_target_after_copy="a" * 64,
            size_source_bytes=10, size_target_bytes=10, copy_attempts=1)
        self.catalog.set_restore_run(drill, phase="done", databases_ok=1, databases_failed=0, ended_at=ended)

    # ------------------------------------------------------------------ the runs that publish
    def publish(self) -> Path:
        """One pass of the scheduled reports: the fleet, server, backup, restore and index pages, then the SLA."""
        out = self.folder / "report_dba"
        lockdown_store.watch_for_pages(self.path)     # as each publishing run does: the lockdown and the restarts of this store
        restart_notice.forget()
        done = inventory_summary.build_inventory_workflow(sqlite_path=self.path, output_dir=out, days=2, date=self.stamp, beauty=1,
                                                          inventory=self._inventory(out))
        assert done["status"] == "SUCCESS", done
        fleet = Path(done["report"]["html"])
        (out / "database-inventory.html").write_bytes(fleet.read_bytes())     # the name the web host serves it by
        publish.publish_html(self.sla(), recent_runs=[], out_dir=out, inventory=data_sources.load_db_instances())
        return out

    def _inventory(self, out: Path) -> Path:
        """The canonical file, as the first run of a node seeds it from its register."""
        path = out / "database-inventory.json"
        if not path.exists():
            out.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(inventory_summary.seed_inventory(inventory_summary.load_inventory())), encoding="utf-8")
        return path

    def sla(self) -> SlaValidationSummary:
        def one(server: str, policy: str, status: str, area: str, now: str = "OK") -> SlaPolicyResult:
            return SlaPolicyResult(
                policy_id=policy, name=policy, target_id=f"{server}/{ENGINES[server]}/APP", scope="instance", category=area, domain=area,
                status=status, objective_percent=99.0, actual_percent=100.0 if status == "PASSED" else 80.0, error_budget_percent=1.0,
                budget_consumed_percent=0.0, budget_remaining_percent=100.0, total_count=10, good_count=10 if status == "PASSED" else 8,
                bad_count=0 if status == "PASSED" else 2, no_data=False, window_hours=24, window_start=text(self.ago(1440)),
                window_end=text(self.now), current_status=now)

        if not self.collected:
            return SlaValidationSummary(status="NO_DATA", policy_count=0, result_count=0, passed_count=0, at_risk_count=0, failed_count=0,
                                        no_data_count=0, window_end=text(self.now), results=())
        results = (one(SQL, "AVAILABILITY", "PASSED", "availability"), one(SQL, "BACKUP_RPO", "FAILED", "backup", "BAD"),
                   one(PG, "AVAILABILITY", "PASSED", "availability"), one(HOST, "DISK_ROOM", "FAILED", "capacity", "BAD"))
        return SlaValidationSummary(status="FAILED", policy_count=3, result_count=4, passed_count=2, at_risk_count=0, failed_count=2,
                                    no_data_count=0, window_end=text(self.now), results=results)


@dataclass(frozen=True)
class Published:
    """The folder as it stood after each pass of one node: ``root/<name>/report_dba``."""

    root: Path
    first: Path     # the first pass of all: each page was written before those after it were there
    locked: Path    # a pass while a lockdown held
    open: Path      # the pass after it was turned off: what a reader finds on an ordinary day
    fresh: Path     # another node's, whose three servers are registered and nothing of them is collected yet


_MADE: list[Published] = []


def published(tmp_path_factory, monkeypatch) -> Published:
    """The folders of the estate, made at the first call of a process."""
    if not _MADE:
        root = tmp_path_factory.mktemp("published")

        def after(node: Node, name: str) -> Path:
            return Path(shutil.copytree(node.publish(), root / name / "report_dba"))

        with monkeypatch.context() as patch:
            node = Node(root / "node", patch)
            lockdown = lockdown_store.LockdownStore(node.path)
            first = after(node, "first")
            lockdown.engage(reason=LOCKED_WHY, by="scrub")
            locked = after(node, "locked")
            lockdown.release(by="operator", note="found again")
            open_again = after(node, "open")
            fresh = Node(root / "fresh_node", patch, collected=False)
            _MADE.append(Published(root, first, locked, open_again, after(fresh, "fresh")))
        restart_notice.forget()
    return _MADE[0]


def read(folder: Path, name: str) -> str:
    return (folder / name).read_text(encoding="utf-8")


def series_of(server: str) -> str:
    return server_report.series_file_name(server)
