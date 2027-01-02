"""The page of a server with no database asks a host's questions, and says nothing that nobody read.

The page of a bare Linux host was held against the host itself on 2026-12-26. Seven of its tiles answered *no such metric*,
to questions about blocking, jobs and replicas, while its own restart, ports and logons stood on none. Its CPU was the one
second an hour that dbabrain's own collection runs in: 76 % on the tile, 42 % over the hour; that afternoon, minutes after a
restart, 99.63 % and CRITICAL. It said *Certificates expired 0* where none was ever looked for, that *PostgreSQL keeps no CPU
total of its own*, that four metrics of another platform were missing, and that the host was up for 137 days an hour after
it had started.
"""

from __future__ import annotations

import json
import time

import pytest

from dbabrain.lib import health_areas, page_rules as rule_table
from dbabrain.reports import inventory_health, page_texts, server_health, server_sections, server_series, workload

NOW = int(time.time())
SHIPPED = json.loads(page_texts.SHIPPED_REPORTS_CONFIG.read_text(encoding="utf-8"))
RULES = SHIPPED["page_rules"]


def _series(code, item, value, *, status="OK", unit="", message="", at=NOW, points=()):
    number = isinstance(value, (int, float))
    return {"code": code, "label": server_series.metric_label(code), "item": item, "unit": unit, "last": value if number else None,
            "numeric": number, "lastText": "" if value is None else str(value), "status": status, "lastAt": at, "message": message,
            "points": list(points), "lowCadence": False}


def _tiles(series, db_type="host", platform="linux", **more):
    return {area["key"]: area for area in server_health.build_areas(series, db_type=db_type, platform=platform, **more)}


SAMPLE = dict(code="OS_CPU_USAGE", item="cpu_usage", unit="percent")


# -- the tiles ------------------------------------------------------------------------------------------------------- #
def test_a_host_has_no_tile_that_only_a_database_answers():
    assert list(_tiles([])) == ["availability", "cpu", "memory", "disk_space", "disk_latency", "storage_activity", "security"]
    assert {"blocking", "jobs", "backup", "ha", "tempdb", "long_queries"} <= set(_tiles([], db_type="sqlserver"))


def test_a_server_nobody_said_the_kind_of_keeps_every_tile():
    assert {"blocking", "availability", "ha"} <= set(_tiles([], db_type=""))


def test_a_hosts_own_ports_services_and_restart_are_its_availability():
    port = _series("OS_TCP_PORT_STATUS", "192.0.2.10:8080", "OPEN")
    service = _series("OS_SERVICE_STATUS", "sshd", "active")
    calm = _tiles([port, service, _series("OS_REBOOT_PENDING", "reboot_pending", "false")])["availability"]
    assert (calm["status"], calm["value"]) == ("OK", "OPEN")

    waiting = _tiles([port, service, _series("OS_REBOOT_PENDING", "reboot_pending", "true", status="WARNING")])["availability"]
    assert (waiting["status"], waiting["value"]) == ("WARNING", "true") and "Pending reboot" in waiting["detail"]

    restart = _series("HOST_RESTART", "restart:2026-12-26T07:00:34Z", 1506, status="CRITICAL", unit="event", message="down_seconds=1506; shutdown=unexpected")
    down = _tiles([port, service, restart])["availability"]
    assert (down["status"], down["value"]) == ("CRITICAL", "event"), "1506 are the seconds it was down, not events"
    assert down["notOk"][0]["message"] == "down_seconds=1506; shutdown=unexpected"


def test_a_host_whose_ports_nobody_named_is_available_by_its_services():
    tile = _tiles([_series("OS_TCP_PORT_STATUS", "tcp_port_status", "not_configured"), _series("OS_SERVICE_STATUS", "auto_services", 0, unit="services"),
                   _series("OS_SERVICE_STATUS", "Windows Time", "Running")], platform="windows")["availability"]
    assert tile["value"] == "Running"


def test_a_hosts_patches_and_what_changed_on_it_are_its_security():
    patched = _series("OS_PATCH_AGE", "last_patch", 3, unit="days")
    assert _tiles([patched])["security"]["value"] == "3 days"

    added = _series("SECURITY_HOST_ADMINS_CHANGE", "change:added:group:sudo:mallory", "member", status="ERROR", message="added: group:sudo:mallory")
    tile = _tiles([patched, added])["security"]
    assert tile["status"] == "CRITICAL" and [line["message"] for line in tile["notOk"]] == ["added: group:sudo:mallory"]


def test_a_hosts_disks_and_those_of_an_engine_with_no_reading_of_its_own_have_a_latency():
    disk = _series("OS_DISK_LATENCY_INTERVAL", "sda read", 1.2, unit="ms")
    assert _tiles([disk])["disk_latency"]["value"] == "1.2 ms"
    assert _tiles([disk], db_type="mysql")["disk_latency"]["value"] == "1.2 ms"
    assert _tiles([disk], db_type="postgresql")["disk_latency"]["value"] == "not collected", "its own metric is the one missing"


def test_a_tile_with_no_figure_yet_says_why():
    disk = _series("OS_DISK_LATENCY_INTERVAL", "sda read", None, unit="ms", message="counters reset (the host booted between the reads) - not graded, warn_ms=20")
    assert _tiles([disk])["disk_latency"]["detail"].endswith("counters reset (the host booted between the reads) - not graded")


# -- which rule graded it ---------------------------------------------------------------------------------------------- #
def test_a_tile_says_the_report_judged_it_only_of_what_the_report_judged():
    swap = _series("OS_MEMORY_USAGE", "swap_usage", 99.93, status="WARNING", unit="percent")
    assert _tiles([swap])["memory"]["reportJudged"] is False
    ple = _series("PAGE_LIFE_EXPECTANCY", "page_life_expectancy", 1500, unit="seconds")
    assert _tiles([ple], db_type="sqlserver")["memory"]["reportJudged"] is True
    assert _tiles([_series("OS_DISK_USAGE", "disk_iops", 40, unit="iops")])["storage_activity"]["reportJudged"] is False


def test_the_rule_on_a_tile_is_the_one_that_grades():
    memory = page_texts.area_text("memory", "threshold", db_type="host")
    assert "swap or page file: WARN" in memory and "never CRITICAL" in memory and "report" not in memory
    assert "queue length" not in page_texts.area_text("storage_activity", "threshold", db_type="host", platform="linux")
    assert "45 days" in page_texts.area_text("security", "threshold", db_type="host")


# -- the hour before the second ------------------------------------------------------------------------------------------ #
def _stored(code, item, samples, *, unit="percent", message=""):
    """One series as the store hands it: ``samples`` is ``(seconds ago, value, status)``, oldest first."""
    rows = [[NOW - ago, value, status] for ago, value, status in samples]
    return {"metric_code": code, "metric_item": item, "metric_unit": unit, "message": message, "samples": json.dumps(rows),
            "last_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(rows[-1][0]))}


BUSY_SECOND = _stored("OS_CPU_USAGE", "cpu_usage", [(7000, 31, "OK"), (3500, 96, "CRITICAL"), (60, 98, "CRITICAL")])
CALM_HOUR = [(1830, 41, "OK"), (930, 43, "OK"), (30, 42.5, "OK")]


def _judged(*stored):
    series, _ = server_series.load_server_series(list(stored), days=7)
    return series


def test_the_cpu_tile_reads_the_whole_interval_and_the_one_second_opens_no_incident():
    stored = (BUSY_SECOND, _stored("OS_CPU_BUSY_INTERVAL", "host", CALM_HOUR, unit="%"))
    series = _judged(*stored)
    tile = _tiles(series)["cpu"]

    assert (tile["status"], tile["value"], tile["sourceCode"]) == ("OK", "42.5%", "OS_CPU_BUSY_INTERVAL")
    judged_elsewhere = [(entry["code"], entry["item"]) for entry in series if entry.get("supersededBy")]
    history = server_series.load_alert_history(stored, days=7, leave_out=judged_elsewhere)
    assert server_health.build_timeline(history, now=NOW) == []
    assert server_health.build_problems(series, now=NOW) == []


def test_a_busy_hour_is_still_a_finding():
    series = _judged(BUSY_SECOND, _stored("OS_CPU_BUSY_INTERVAL", "host", [(1830, 96, "OK"), (930, 97, "CRITICAL"), (30, 98, "CRITICAL")], unit="%"))
    assert (_tiles(series)["cpu"]["status"], _tiles(series)["cpu"]["value"]) == ("CRITICAL", "98%")
    assert [problem["code"] for problem in server_health.build_problems(series, now=NOW)] == ["OS_CPU_BUSY_INTERVAL"]


def test_minutes_after_a_restart_the_second_is_shown_and_judges_nothing():
    reset = _stored("OS_CPU_BUSY_INTERVAL", "host", [(1830, 41, "OK"), (930, 43, "OK"), (30, None, "OK")], unit="%", message="counters reset - not graded")
    tile = _tiles(_judged(BUSY_SECOND, reset))["cpu"]
    assert (tile["status"], tile["value"]) == ("OK", "97%") and "one sample, not judged" in tile["detail"]


@pytest.mark.parametrize("other", [
    [],
    [_stored("OS_CPU_BUSY_INTERVAL", "host", [(200_000, 41, "OK"), (190_000, 43, "OK"), (180_000, 42, "OK")], unit="%")],
])
def test_without_the_interval_or_with_one_that_runs_no_more_the_second_is_judged_as_before(other):
    assert _tiles(_judged(BUSY_SECOND, *other))["cpu"]["status"] == "CRITICAL"


def test_the_fleet_page_reads_the_same_figure_and_drops_the_same_finding():
    def row(code, item, value, status, ago, message=""):
        return {"metric_code": code, "metric_item": item, "metric_value": value, "metric_unit": "percent", "status": status, "message": message,
                "collected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - ago))}

    rows = [row("OS_CPU_USAGE", "cpu_usage", "97", "CRITICAL", 60, "logical_cpus=8, cores=4"), row("OS_CPU_BUSY_INTERVAL", "host", "42.5", "OK", 30)]
    code_map = {(one["metric_code"], one["metric_item"]): one for one in rows}
    inventory_health._give_way(code_map, RULES)

    assert inventory_health._superseded(rows[0], code_map, RULES) and not inventory_health._superseded(rows[1], code_map, RULES)
    cpu = inventory_health.build_os_health(code_map)["cpu"]
    assert (cpu["usage_percent"], cpu["status"], cpu["logical_cpus"]) == (42.5, "OK", 8)


def test_only_a_sample_that_is_held_may_give_way_and_the_other_metric_is_named():
    wrong = json.loads(json.dumps(SHIPPED))
    ple = next(metric for metric in wrong["page_rules"]["judged_metrics"] if metric["code"] == "PAGE_LIFE_EXPECTANCY")
    ple["superseded_by"] = "OS_MEMORY_PRESSURE"
    with pytest.raises(ValueError, match="superseded_by is not a field"):
        rule_table.stated_page_rules(wrong)


# -- what nobody read ---------------------------------------------------------------------------------------------------- #
def test_certificates_nobody_looked_for_are_not_counted_as_none():
    assert inventory_health.build_security_health({})["certificates_expired"] is None
    said = [label for label, _ in server_sections._security_rows({"collected": True, "certsExpired": None, "certsExpiring30d": None})]
    assert not [label for label in said if label.startswith("Certificates")]
    assert ["Certificates expired", "0"] in [[a, str(b)] for a, b in server_sections._security_rows({"collected": True, "certsExpired": 0, "certsExpiring30d": 2})]


def test_a_host_has_no_note_on_how_a_databases_cpu_is_counted():
    rows = [{"metric_code": workload.OS_CPU_CODE, "metric_item": item, "metric_value": value, "metric_unit": "ms", "status": "LOGGING",
             "collected_at": f"2026-12-26T0{hour}:00:00Z", "message": "source=/proc/stat, logical_cpus=8, counters_since=2026-12-20, db_process=none: no database process"}
            for hour, busy in ((1, 1000), (2, 2000)) for item, value in (("host_busy_ms", busy), ("host_idle_ms", busy * 5))]

    assert workload.build_workload(rows, db_type="host")["cpuNote"] == ""
    assert "postmaster" in workload.build_workload(rows, db_type="postgresql")["cpuNote"]
    assert "PostgreSQL" not in workload.build_workload(rows, db_type="mysql")["cpuNote"]


def test_a_metric_of_another_platform_is_not_missing_here():
    seen = [{"metric_code": "OS_CPU_USAGE", "db_type": "host", "collector_type": "cmd", "last_attempt": "2026-12-26T07:00:00Z",
             "last_success": "2026-12-26T07:00:00Z", "status": "OK", "message": ""}]

    def missing(platform):
        return {row["code"] for row in server_series.build_freshness(seen, now=NOW, days=2, platform=platform)["notCollected"]}

    assert "OS_CERTIFICATE_EXPIRY" not in missing("linux") and "OS_CERTIFICATE_EXPIRY" in missing("windows")
    assert "OS_MEMORY_COUNTERS" in missing("linux") and "OS_MEMORY_COUNTERS" not in missing("Windows")
    assert not {"ORACLE_ALERT_LOG_FILE", "OS_DISK_LATENCY"} & (missing("linux") | missing("windows")), "another engine's, and one for a way of reaching a host"
    assert {"OS_CERTIFICATE_EXPIRY", "OS_MEMORY_COUNTERS"} <= missing(""), "not known which platform: every one is counted"


def test_the_uptime_is_the_newest_word_on_it():
    code_map = {("OS_INFO", "last_boot_time"): {"metric_value": "2026-08-10T02:05:19Z", "message": "uptime_seconds=11894092", "status": "OK"},
                ("HOST_RESTART", "boot"): {"metric_value": "926", "status": "OK", "message": "last_boot=2026-12-26T07:00:34Z; uptime_seconds=926; restarts=2"}}
    info = inventory_health.build_os_health(code_map)["os_info"]
    assert (info["last_boot_time"], info["uptime_seconds"]) == ("2026-12-26T07:00:34Z", 926)


@pytest.mark.parametrize("total, percent, said", [(0, 0, "none: this host has no swap"), (8, 0, "0%"), (None, None, None)])
def test_a_host_without_swap_says_so_and_not_that_none_of_it_is_used(total, percent, said):
    rows = dict(server_sections._host_rows({"hostname": "h", "swapTotalGB": total, "swapPct": percent}))
    assert rows.get("Swap / page file used") == said


def test_an_area_said_for_an_engine_wrongly_is_refused():
    document = {"health_areas": [{"key": "mine", "engines": "host", "selectors": [{"code": "OS_CPU_USAGE"}]}]}
    with pytest.raises(ValueError, match="engines must be a list of texts"):
        health_areas.stated_health_areas(document)
