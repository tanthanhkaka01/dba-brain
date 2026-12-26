"""A server's pages count what there is to act on: a row that sums up others is not one more, and the checks nobody could
read are one finding (2.7.0.74).

Counted on 2026-12-23, 17 findings of the estate's pages were rows that sum up others beside them - *databases*
WARNING over the one database that is; two expired certificates read as three CRITICALs - and 32 amber lines said only that
a check could not be read, twenty of them of one host whose SSH did not answer. The operator: *fix it*. What must not
happen on the way: a summary that is the only thing said stops counting, or a server nobody can read turns green.

Both pages are built from one store as a node builds them, and must give one answer.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from dbabrain.db.metric_results import MetricResult
from dbabrain.lib import health_model, report_texts
from dbabrain.lib.data_sources import load_metric_definition_records
from dbabrain.metrics import collector
from conftest import metric_run, present_copies, shipped_config
from test_a_backup_card_says_what_is_true_from_the_rows_to_the_reader import IP, SERVER, _text
from test_a_tile_and_the_verdict_above_it_agree import CPU, TO_LOGGING, _Node

REPO_ROOT = Path(__file__).resolve().parents[2]
SSH = "Could not place the script on 192.0.2.41: SSH connect to dba@192.0.2.41:22 timed out after {} seconds."
OS_CHECKS = ("OS_DISK_USAGE", "OS_MEMORY_USAGE", "OS_UPTIME", "OS_TIME_SYNC")


class _Server(_Node):
    def failed(self, code: str, message: str, *, status: str = "") -> None:
        """A collection of ``code`` that raised, as the engine files one: no item, no value, its own error type."""
        metric = self.definitions[code]
        self.runs += 1
        run = metric_run(self.store, self.runs)
        made = collector._metric_result(metric, self.target, 5, _text(self.now), message=message, collector_failed=True,
                                        status=status or metric.execution_error_severity)
        self.store.insert_results(run_id=run, results=[MetricResult(**{**made.__dict__, "server_id": SERVER, "ip": IP})])

    def nothing(self, code: str) -> None:
        """A collection that got no row where one was due."""
        self.collect(code, [{"metric_item": None, "metric_value": None, "metric_unit": None, "status": "NO_DATA",
                             "message": "Collector returned no rows."}])

    def read(self) -> tuple[dict, dict, list[dict]]:
        """The server page, the server's row on the fleet page, and the fleet page's cards."""
        from dbabrain.reports import inventory_report

        _scope, models = self.models()
        page, fleet = self.server_page(), models[0]
        # A figure is worded by each page (92% / 92 percent); which findings there are, and how many, is not.
        both = [[(group["code"], group["severity"], group["count"], [item["item"] for item in group["items"]])
                 for group in problems] for problems in (page["problems"], fleet["problems"])]
        assert both[0] == both[1], "the two pages list one server's findings alike"
        assert (page["health"]["critical"], page["health"]["warning"]) == (
            fleet["severity"]["critical_rows"], fleet["severity"]["warning_rows"]), "and count them alike"
        return page, fleet, inventory_report.build_triage(models)


@pytest.fixture
def server(tmp_path, monkeypatch):
    found = _Server(tmp_path, monkeypatch)
    found.often("OS_CPU_USAGE", [{**CPU, "metric_value": "9", "status": "OK", "message": "cpu 9%"}])
    return found


def _row(item: str, status: str, value: str = "1") -> dict:
    return {"metric_item": item, "metric_value": value, "metric_unit": "count", "status": status, "message": f"{item} says {status}"}


def _items(page: dict, code: str) -> list[str]:
    return [item["item"] for group in page["problems"] if group["code"] == code for item in group["items"]]


# ------------------------------------------------------------------------------------------- a row that sums up others

def test_two_expired_certificates_are_two_criticals_and_not_three(server):
    """The case that failed."""
    server.often("SECURITY_CERTIFICATE_EXPIRY", [_row("A1\\one", "CRITICAL"), _row("A1\\two", "CRITICAL"),
                                                 _row("certificates :: summary", "CRITICAL", "2")])
    page, _fleet, _cards = server.read()
    assert _items(page, "SECURITY_CERTIFICATE_EXPIRY") == ["A1\\one", "A1\\two"]
    assert (page["health"]["status"], page["health"]["critical"]) == ("CRITICAL", 2)


@pytest.mark.parametrize(("code", "own", "summary"), [
    ("DATABASE_SAFETY_SETTINGS", "ARDB", "databases"), ("SECURITY_FAILED_LOGINS", "failed_login\\sa", "failed_logins :: 24h"),
    ("LOCK_TRANSACTION_HOLDERS", "SPID=181", "lock_scan_sampled"), ("SQL_AGENT_JOB_OWNER", "job_owner\\nightly", "job_owners"),
    ("POSTGRES_TABLE_BLOAT", "public.orders", "drs :: dead_tuple_backlog"),
    ("MAINTENANCE_STATISTICS_AGE", "HR.EMPLOYEES", "statistics_age :: summary"),
    ("SECURITY_LOGIN_HEALTH", "password_expired\\HR", "login_health :: summary"),
    ("MAINTENANCE_HEAP_FRAGMENTATION", "PAYDB\\dbo.log", "heap_fragmentation :: summary"),
    ("MAINTENANCE_INDEX_FRAGMENTATION", "shop.orders", "table_fragmentation :: summary")])
def test_every_metric_that_sums_itself_up_counts_its_items_alone(server, code, own, summary):
    server.often(code, [_row(own, "WARNING"), _row(summary, "WARNING")])
    page, _fleet, _cards = server.read()
    assert _items(page, code) == [own] and page["health"]["warning"] == 1


def test_a_summary_whose_items_are_only_recorded_is_the_finding_and_counts(server):
    """Login health and the age of statistics grade their summary alone: 33 of the 50 such rows on 2026-12-23. To
    drop those would have been 33 findings nobody is told of."""
    server.often("SECURITY_LOGIN_HEALTH", [_row("password_old\\sa", "LOGGING"), _row("login_health :: summary", "WARNING")])
    page, _fleet, _cards = server.read()
    assert _items(page, "SECURITY_LOGIN_HEALTH") == ["login_health :: summary"]
    assert (page["health"]["status"], page["health"]["warning"]) == ("WARNING", 1)


def test_a_summary_graver_than_every_item_it_sums_is_kept(server):
    server.often("SECURITY_CERTIFICATE_EXPIRY", [_row("A1\\one", "WARNING"), _row("certificates :: summary", "CRITICAL")])
    page, _fleet, _cards = server.read()
    assert (page["health"]["status"], page["health"]["critical"]) == ("CRITICAL", 1)


def test_a_check_that_failed_is_no_item_its_summary_can_hide_behind():
    findings = [{"code": "X", "item": health_model.COLLECTOR_ITEM, "severity": "WARNING", "unread": True, "label": "X"},
                {"code": "X", "item": "x :: summary", "severity": "WARNING", "sumsUp": True, "label": "X"}]
    assert [group["code"] for group in health_model.group_findings(findings, now=0)] == [health_model.UNREAD_CODE, "X"]


def test_a_summary_the_definitions_name_is_an_item_its_collector_writes():
    """A renamed item would be counted twice again and nothing else would say so."""
    for path in present_copies("data/metric_definitions.json", "data/metric_definitions.example.json",
                               "dbabrain/metrics/catalogue/metric_definitions.json"):
        named = 0
        for metric in load_metric_definition_records(REPO_ROOT / path):
            names = (metric.get("report_policy") or {}).get("summary_items") or []
            if not names:
                continue
            files = [variant["file"] for variant in metric.get("variants") or [] if variant.get("file")]
            texts = [(collector_file(name)).read_text(encoding="utf-8-sig") for name in files]
            for name in names:
                named += 1
                literal = f"{name[1:]}'" if name.startswith("*") else f"'{name}'"
                assert any(literal in text for text in texts), f"{path}: {metric['metric_code']}: {name}"
        assert named == 17, path


def collector_file(name: str) -> Path:
    return Path(collector.__file__).resolve().parent / "collectors" / name


def test_a_node_s_own_definitions_are_given_the_names_and_a_node_that_states_them_keeps_its_own():
    shipped = json.loads(shipped_config("metric_definitions.json").read_text(encoding="utf-8"))
    node = json.loads(json.dumps(shipped))
    for metric in node["metrics"]:
        (metric.get("report_policy") or {}).pop("summary_items", None)
        if metric["metric_code"] == "DATABASE_SAFETY_SETTINGS":
            metric["report_policy"]["summary_items"] = []
    changes = report_texts.state_metric_texts(node, shipped)
    stated = {metric["metric_code"]: (metric.get("report_policy") or {}).get("summary_items") for metric in node["metrics"]}
    assert stated["SECURITY_CERTIFICATE_EXPIRY"] == ["certificates :: summary"] and stated["DATABASE_SAFETY_SETTINGS"] == []
    assert {change["field"] for change in changes} == {"report_policy.summary_items"} and len(changes) == 15
    assert report_texts.state_metric_texts(node, shipped) == [], "a second run writes nothing"


# ------------------------------------------------------------------------------------------- checks nobody could read

def test_a_host_that_did_not_answer_is_one_warning_that_names_every_check(server):
    """The case that failed: one amber line a metric for one SSH that timed out."""
    for seconds, code in zip((30, 60, 120, 30), OS_CHECKS):
        server.failed(code, SSH.format(seconds))
    page, _fleet, cards = server.read()
    [group] = page["problems"]
    assert (group["code"], group["severity"], group["count"]) == (health_model.UNREAD_CODE, "WARNING", 1)
    assert group["headline"] == "4 checks could not be read" and group["action"] == health_model.COLLECTOR_FAILURE_ACTION
    assert {check["code"] for check in group["checks"]} == set(OS_CHECKS) and all("timed out" in c["detail"] for c in group["checks"])
    [said] = [item["detail"] for item in group["items"]]
    assert all(check["label"] in said for check in group["checks"]) and said.count("SSH connect") == 1, "one reason, once"
    assert (page["health"]["status"], page["health"]["warning"]) == ("WARNING", 1), "not one green for four unread"
    [card] = [card for card in cards if "Checks not read" in card["title"] + card["body"]]
    assert all(str(check["label"]) in card["body"] for check in group["checks"]), "the fleet page names them too"
    assert "timed out after" in card["body"], "and says what each met"


def test_two_reasons_are_said_apart_and_an_empty_answer_is_one_of_them(server):
    server.failed("SQL_AGENT_JOB_INVENTORY", "SQL execution failed: The SELECT permission was denied on the object 'sysjobservers'")
    server.nothing("STORAGE_DAYS_TO_FULL")
    page, _fleet, _cards = server.read()
    [group] = page["problems"]
    assert group["headline"] == "2 checks could not be read" and " | " in group["items"][0]["detail"]
    assert "permission was denied" in group["items"][0]["detail"] and "Collector returned no rows" in group["items"][0]["detail"]


def test_an_error_of_no_known_kind_is_an_unread_check_all_the_same(server):
    """Its words match none of the kinds a failure is filed by, so its row says it by having neither item nor value."""
    server.failed("OS_UPTIME", "Could not place the script on 192.0.2.41: No space left on device")
    page, _fleet, _cards = server.read()
    assert [group["code"] for group in page["problems"]] == [health_model.UNREAD_CODE]


def test_one_unread_check_is_said_in_the_singular(server):
    server.failed("OS_UPTIME", SSH.format(30))
    page, _fleet, _cards = server.read()
    assert [group["headline"] for group in page["problems"]] == ["1 check could not be read"]


def test_a_critical_about_not_reading_keeps_its_level_and_its_own_line(server):
    """``INSTANCE_STATUS`` that cannot connect is the outage, not a gap in the monitoring."""
    assert server.definitions["INSTANCE_STATUS"].connection_error_severity == "CRITICAL"
    server.failed("INSTANCE_STATUS", "sqlserver connect to 192.0.2.250:1433 failed: connection refused", status="CRITICAL")
    server.failed("OS_UPTIME", SSH.format(30))
    page, _fleet, _cards = server.read()
    assert [(group["code"], group["severity"]) for group in page["problems"]] == [
        ("INSTANCE_STATUS", "CRITICAL"), (health_model.UNREAD_CODE, "WARNING")]
    assert (page["health"]["status"], page["health"]["critical"], page["health"]["warning"]) == ("CRITICAL", 1, 1)


def test_a_reading_that_talks_of_a_permission_is_a_finding_of_its_own(server):
    server.often("DATABASE_CHECKDB", [{**_row("checkdb_coverage", "WARNING", "UNREADABLE"),
                                       "message": "User 'guest' does not have permission to run DBCC DBINFO"}])
    page, _fleet, _cards = server.read()
    assert [group["code"] for group in page["problems"]] == ["DATABASE_CHECKDB"]


def test_page_life_expectancy_that_was_not_read_is_not_graded_ok_by_the_number_it_has_not_got(server):
    """It is graded by its value, and no value read OK: the one check whose failure neither page listed."""
    server.failed("PAGE_LIFE_EXPECTANCY", "SQL execution failed: VIEW SERVER STATE permission was denied")
    page, _fleet, _cards = server.read()
    assert [group["code"] for group in page["problems"]] == [health_model.UNREAD_CODE]
    assert page["health"]["status"] == "WARNING"


def test_a_reading_with_a_value_and_no_item_is_a_reading(server):
    """What a volume without a name was until its collector named it: 83 GB free, printed as a collector that failed."""
    server.collect("STORAGE_DISK_FREE_SPACE", [{**_row("", "WARNING", "83.06"), "metric_item": None}])
    page, _fleet, _cards = server.read()
    assert [group["code"] for group in page["problems"]] == ["STORAGE_DISK_FREE_SPACE"]


def test_unread_checks_nobody_is_told_of_are_silenced_together_and_one_that_is_told_is_enough(server):
    for code in OS_CHECKS[:2]:
        server.failed(code, SSH.format(30))
    server.silence(**{code: {"severity_map": TO_LOGGING} for code in OS_CHECKS[:2]})
    page, fleet, _cards = server.read()
    assert page["problems"][0]["items"][0]["silencedTo"] == "LOGGING" and fleet["silenced"] == 1
    server.silence(OS_DISK_USAGE={"severity_map": TO_LOGGING})
    page, fleet, _cards = server.read()
    assert page["problems"][0]["items"][0]["silencedTo"] == "" and fleet["silenced"] == 0
    assert [check["silencedTo"] for check in page["problems"][0]["checks"]] == ["LOGGING", ""]


def test_the_check_answers_again_and_the_line_is_gone(server):
    server.failed("OS_UPTIME", SSH.format(30))
    server.now = server.now + dt.timedelta(seconds=1)
    server.collect("OS_UPTIME", [{**_row("uptime", "OK", "90"), "metric_unit": "days"}])
    page, _fleet, _cards = server.read()
    assert page["problems"] == [] and page["health"]["status"] == "HEALTHY"


# ------------------------------------------------------------------------------------------- one volume, one line

VOLUME = {"metric_item": "/var/opt/mssql/data", "metric_value": "83.06", "metric_unit": "GB", "status": "WARNING",
          "message": "drive=/var/opt/mssql/data, free_gb=83.06, total_gb=1004.35, free_pct=8.27, used_pct=91.73, named_by=folder"}
ROOT = {"metric_item": "/", "metric_value": "92", "metric_unit": "percent", "status": "WARNING",
        "message": "/ usage is 92 percent. total_gb=1004.35, used_gb=879.45, free_gb=83.06, free_percent=8.00, filesystem=ext4"}


def _volumes(server) -> tuple[list[str], str, list[str]]:
    page, fleet, _cards = server.read()
    tile = next(area for area in page["areas"] if area["key"] == "disk_space")
    return [volume["name"] for volume in page["volumes"]["volumes"]], json.dumps(tile), [disk["m"] for disk in fleet["disks"]]


def test_a_volume_named_by_its_folder_is_not_a_second_one_beside_the_operating_system_s(server):
    server.often("OS_DISK_USAGE", [ROOT])
    server.often("STORAGE_DISK_FREE_SPACE", [VOLUME])
    names, tile, disks = _volumes(server)
    assert names == ["/"] and [disk.strip() for disk in disks] == ["/"]
    assert "2 volumes" not in tile and "/ 879 / 1,004 GB used / total" in tile, tile


def test_where_the_operating_system_is_not_read_the_folder_is_the_volume(server):
    server.often("STORAGE_DISK_FREE_SPACE", [VOLUME])
    names, _tile, disks = _volumes(server)
    assert names == ["/var/opt/mssql/data"] and disks == ["/var/opt/mssql/data"]


def test_a_disk_reading_that_stopped_does_not_stand_for_the_volume_read_now(server):
    for hours in (30, 29, 28):
        server.collect("OS_DISK_USAGE", [ROOT], at=hours * 60)
    server.often("STORAGE_DISK_FREE_SPACE", [VOLUME])
    names, _tile, disks = _volumes(server)
    assert "/var/opt/mssql/data" in names and "/var/opt/mssql/data" in disks


# ------------------------------------------------------------------------------------------- a copy nobody can place

NOT_READ = {"metric_item": "PLACEMENT | PAYDB", "metric_value": "not read", "metric_unit": None, "status": "WARNING",
            "message": "same_drive_as_data=1, off_host=0, judged_on=FULL, kept=on the drive of the data and on a device "
                       "(backup software or tape) - where that copy is kept is not read, device={12}7, example=D:\\SQLBK\\PAYDB.bak"}


@pytest.mark.parametrize(("offload", "status", "kept"), [("verified", "OK", "off host"), ("failed", "WARNING", "not read"),
                                                         (None, "WARNING", "not read")])
def test_a_copy_the_catalog_proved_off_the_host_answers_for_the_one_msdb_cannot_place(server, offload, status, kept):
    server.backup("full", 60, offload=offload)
    [row] = server.collect("STORAGE_FILE_PLACEMENT", [dict(NOT_READ)])
    assert (row["status"], row["metric_value"]) == (status, kept)
