"""A host or instance restart is its own CRITICAL message, naming the alerts it caused, and every report
page leads with it for the period the estate states.

The operator, 2026-12-11: a Windows Server of the estate restarted twice for Windows Update (down 08:40,
up 08:42, down 08:43, up 08:46 +07) and Telegram carried "Connection failed" on metric after metric -
nothing said the host restarted, from when to when, by whom. Asked for:

* one clear alert per restart, CRITICAL whether planned or not (that cannot be read), not a line in the
  bundle among the failures it explains;
* the "Connection failed" reads of that server during it named as part of it;
* a red block at the top of the report pages, for a period - "24 hours or so", stated in
  ``reports_config.json`` ``restart_notice_hours``, never in code;
* a run of restarts counted as each one: the second message says it is the second.
"""

from __future__ import annotations

import dataclasses

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import metric_run

from dbabrain.db import DbaBrainStore, lockdown_store, restart_notice
from dbabrain.lib import data_sources, restart_block, restart_events
from dbabrain.lib.errors import InvalidConfig
from dbabrain.lib.telegram_severity import classify_message
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.reports.metrics_reports import create_metric_report_for_level

SERVER = "ACME-192-0-2-10"


def _at(minutes_ago: float) -> datetime:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).replace(microsecond=0)


def _text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(code: str, item: str, *, status: str, unit: str | None = None, message: str = "",
         at: datetime, value: str | None = None) -> MetricResult:
    return MetricResult(target_id=f"{SERVER}/sqlserver/MSSQLSERVER", server_id=SERVER, ip="192.0.2.10",
                        db_type="sqlserver", db_name="MSSQLSERVER", metric_code=code, metric_item=item,
                        metric_value=value, metric_unit=unit, status=status, importance=5, message=message,
                        collected_at=_text(at))


def _host_restart(down: datetime, up: datetime, by: str, reason: str, *, read_at: datetime) -> MetricResult:
    seconds = int((up - down).total_seconds())
    return _row("HOST_RESTART", f"restart:{_text(up)}", status="CRITICAL", unit="event", at=read_at, value=str(seconds),
                message=f"kind=host; down={_text(down)}; up={_text(up)}; down_seconds={seconds}; shutdown=clean; "
                        f"by={by} (HOST-A); user=NT AUTHORITY\\SYSTEM; reason={reason}; type=restart")


def _connect_failed(code: str, status: str, at: datetime) -> MetricResult:
    return _row(code, "", status=status, at=at,
                message="Connection failed: sqlserver connect to 192.0.2.10:1433 failed: (20009, 'unreachable')")


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "runtime.sqlite"
    monkeypatch.setattr("dbabrain.reports.metrics_reports.load_metric_targets", lambda **_: [])
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
    return path


def _insert(path, rows):
    metric_store = MetricStore(path)
    metric_store.insert_results(run_id=metric_run(metric_store, 1), results=rows)


def _reports(path):
    return DbaBrainStore(path).fetch_reports_for_push(limit=20)


def test_a_restart_is_its_own_critical_message_naming_who_asked_and_the_alerts_it_caused(store):
    down, up = _at(20), _at(18)
    _insert(store, [
        _connect_failed("INSTANCE_STATUS", "CRITICAL", _at(19.5)),
        _connect_failed("INSTANCE_STATUS", "CRITICAL", _at(19)),
        _connect_failed("LOG_REUSE_WAIT", "WARNING", _at(19)),
        _host_restart(down, up, r"C:\Windows\system32\svchost.exe", "Operating System: Service pack (Planned)",
                      read_at=_at(16)),
    ])
    result = create_metric_report_for_level(sqlite_path=store, report_code="rp_metric_hourly_critical",
                                            level="critical", freshness_seconds=3600, unreported_only=True)
    reports = {r["report_name"].endswith("- restart"): r for r in _reports(store)}
    assert result["created"] == 2 and set(reports) == {True, False}
    restart = reports[True]["report_text"]
    first = restart.splitlines()[0]
    assert first == f"CRITICAL HOST RESTARTED: {SERVER} (192.0.2.10) - 1 time in the last 24h"
    assert classify_message(restart) == "critical"
    assert r"by C:\Windows\system32\svchost.exe (HOST-A) as NT AUTHORITY\SYSTEM" in restart
    assert "reason: Operating System: Service pack (Planned)" in restart and "(2m00s)" in restart
    assert "INSTANCE_STATUS CRITICAL x2" in restart and "Those alerts were this restart." in restart
    # Not also a line of the bundle, where it would sit among the failures it explains.
    assert "HOST_RESTART" not in reports[False]["report_text"]
    assert "INSTANCE_STATUS" in reports[False]["report_text"]


def test_a_restart_alone_is_a_message_and_is_told_once(store):
    _insert(store, [_host_restart(_at(20), _at(18), "shutdown.exe", "Other (Planned)", read_at=_at(16))])
    first = create_metric_report_for_level(sqlite_path=store, report_code="rp_metric_hourly_critical",
                                           level="critical", freshness_seconds=3600, unreported_only=True)
    assert first["created"] == 1 and first["marked_daily_report_rows"] == 1
    again = create_metric_report_for_level(sqlite_path=store, report_code="rp_metric_hourly_critical",
                                           level="critical", freshness_seconds=3600, unreported_only=True)
    assert again["created"] == 0 and len(_reports(store)) == 1


def test_the_second_restart_of_a_run_says_it_is_the_second_and_names_the_first(store):
    _insert(store, [_host_restart(_at(30), _at(28), "svchost.exe", "Operating System: Service pack (Planned)",
                                  read_at=_at(26))])
    create_metric_report_for_level(sqlite_path=store, report_code="rp_metric_hourly_critical", level="critical",
                                   freshness_seconds=3600, unreported_only=True)
    _insert(store, [_host_restart(_at(25), _at(22), "TrustedInstaller.exe", "Operating System: Upgrade (Planned)",
                                  read_at=_at(20))])
    create_metric_report_for_level(sqlite_path=store, report_code="rp_metric_hourly_critical", level="critical",
                                   freshness_seconds=3600, unreported_only=True)
    second = [r["report_text"] for r in _reports(store) if "TrustedInstaller" in r["report_text"]]
    assert len(second) == 1
    lines = second[0].splitlines()
    assert lines[0].endswith("- 2 times in the last 24h")
    assert "Told before, in the same window:" in lines
    assert "svchost.exe" in lines[lines.index("Told before, in the same window:") + 1]


# ------------------------------------------------------------- told once, by the report (2.1.0)
# The operator, 2026-12-11: telling an event once is the report side's job. The collector reads a restart
# on every pass of its look-back and each read is stored; the level report tells it once
# (metrics_reports._events_not_told), on the marks every level report writes.
def _critical(store):
    return create_metric_report_for_level(sqlite_path=store, report_code="rp_metric_hourly_critical",
                                          level="critical", freshness_seconds=3600, unreported_only=True)


def test_a_restart_read_again_on_the_next_pass_is_not_told_again(store):
    down, up = _at(20), _at(18)
    _insert(store, [_host_restart(down, up, "shutdown.exe", "Other (Planned)", read_at=_at(16))])
    assert _critical(store)["created"] == 1
    # The next pass reads the same restart from the host's log and stores it again.
    _insert(store, [_host_restart(down, up, "shutdown.exe", "Other (Planned)", read_at=_at(11))])
    again = _critical(store)
    assert again["created"] == 0 and len(_reports(store)) == 1
    # The repeat is marked told too, so no later report finds it unreported.
    assert _critical(store)["created"] == 0


def test_a_restart_stored_twice_before_any_report_is_one_message_counted_once(store):
    down, up = _at(20), _at(18)
    _insert(store, [_host_restart(down, up, "shutdown.exe", "Other (Planned)", read_at=_at(16)),
                    _host_restart(down, up, "shutdown.exe", "Other (Planned)", read_at=_at(11))])
    assert _critical(store)["created"] == 1
    (text,) = [r["report_text"] for r in _reports(store)]
    assert text.splitlines()[0].endswith("- 1 time in the last 24h")


def test_the_second_restart_of_a_run_counts_the_first_once_though_it_was_read_on_every_pass(store):
    first = (_at(30), _at(28))
    _insert(store, [_host_restart(*first, "svchost.exe", "Operating System: Service pack (Planned)", read_at=_at(26))])
    _critical(store)
    _insert(store, [_host_restart(*first, "svchost.exe", "Operating System: Service pack (Planned)", read_at=_at(20)),
                    _host_restart(_at(25), _at(22), "TrustedInstaller.exe", "Operating System: Upgrade (Planned)",
                                  read_at=_at(20))])
    assert _critical(store)["created"] == 1
    (second,) = [r["report_text"] for r in _reports(store) if "TrustedInstaller" in r["report_text"]]
    assert second.splitlines()[0].endswith("- 2 times in the last 24h")


# A Linux host's boot begins, for its journal, at the first line the account reading it may see. On 2026-12-26 a host began to be
# read as root: the start it had told at 06:33:08 was one of 06:34:09 now, and the alert said three restarts where there were two.
def test_a_start_whose_moment_another_account_reads_otherwise_is_not_told_again(store):
    down = _at(20)
    _insert(store, [_host_restart(down, _at(21), "reboot", "none", read_at=_at(16))])
    assert _critical(store)["created"] == 1
    _insert(store, [_host_restart(down, _at(19.9), "systemd-logind", "System is rebooting.", read_at=_at(11))])
    assert _critical(store)["created"] == 0 and len(_reports(store)) == 1


def test_the_next_real_restart_after_it_is_told_and_counted_right(store):
    down = _at(20)
    _insert(store, [_host_restart(down, _at(21), "reboot", "none", read_at=_at(16))])
    _critical(store)
    _insert(store, [_host_restart(down, _at(19.9), "systemd-logind", "System is rebooting.", read_at=_at(11)),
                    _host_restart(_at(14), _at(12), "shutdown", "patched", read_at=_at(11))])
    assert _critical(store)["created"] == 1
    (text,) = [r["report_text"] for r in _reports(store) if "patched" in r["report_text"]]
    assert text.splitlines()[0].endswith("- 2 times in the last 24h")
    assert "systemd-logind" in text and "by reboot" not in text, "the last reading of the first start"


def test_two_restarts_whose_stop_nobody_can_read_are_two(store):
    def unread(up):
        return _row("HOST_RESTART", f"restart:{_text(up)}", status="CRITICAL", unit="event", at=_at(3),
                    message=f"kind=host; down=unknown; up={_text(up)}; shutdown=unknown; by=not readable")

    _insert(store, [unread(_at(30)), unread(_at(10))])
    assert _critical(store)["created"] == 1
    (text,) = [r["report_text"] for r in _reports(store)]
    assert text.splitlines()[0].endswith("- 2 times in the last 24h")


def test_a_store_that_cannot_say_what_was_told_tells_the_event(store, monkeypatch, capsys):
    _insert(store, [_host_restart(_at(20), _at(18), "shutdown.exe", "Other (Planned)", read_at=_at(16))])

    def broken(self, **_):
        raise RuntimeError("store down")
    monkeypatch.setattr(MetricStore, "reported_events", broken)
    assert _critical(store)["created"] == 1
    assert "[REPORT][EVENT]" in capsys.readouterr().out


def test_an_instance_restart_with_the_host_says_so_under_its_own_header():
    up = _at(5)
    row = _row("INSTANCE_RESTART", f"restart:{_text(up)}", status="CRITICAL", unit="event", at=_at(4),
               message=f"kind=instance; engine=SQL Server; instance=MSSQLSERVER; down=unknown; up={_text(up)}; "
                       "with_host_start=yes; shutdown=unknown; errorlog=not readable: permission denied")
    text = restart_events.telegram_text(server_id=SERVER, ip="192.0.2.10", new_rows=[row], lookback_hours=24)
    assert text.startswith(f"CRITICAL INSTANCE RESTARTED: {SERVER}")
    assert "SQL Server MSSQLSERVER up " in text and "(down time not readable)" in text
    assert "with the host's own start" in text and "error log not readable: permission denied" in text


def test_a_start_after_a_log_without_a_shutdown_line_tells_the_last_write_as_itself_not_as_down():
    up = _at(5)
    row = _row("INSTANCE_RESTART", f"restart:{_text(up)}", status="CRITICAL", unit="event", at=_at(4),
               message=f"kind=instance; engine=SQL Server; instance=MSSQLSERVER; down=unknown; up={_text(up)}; "
                       "with_host_start=no (the host was up before it: the service alone restarted); "
                       "shutdown=unexpected (the log before ends without a shutdown line - power off, crash or a "
                       "killed process - down after its last write, not to be read closer); "
                       "last_log=2026-11-28T07:38:00Z; errorlog=read")
    text = restart_events.telegram_text(server_id=SERVER, ip="192.0.2.10", new_rows=[row], lookback_hours=24)
    assert "(down time not readable)" in text and "down 2026-11-28" not in text
    assert "the log before last written 2026-11-28 07:38:00 +00" in text


# ------------------------------------------------------------------------------------------- the page
def test_the_block_names_the_servers_that_restarted_in_the_stated_hours():
    alert = restart_block.render(24, [(f"{SERVER} 192.0.2.10 - host restarted 2x: ...", ())])
    assert 'class="dbo-alert dbo-restarts" role="alert"' in alert
    assert "Restarted in the last 24 h - 1 server" in alert and f"<li>{SERVER} 192.0.2.10" in alert
    assert restart_block.render(24, []) == ""


def test_the_page_block_reads_the_store_the_pages_watch_and_only_the_stated_window(tmp_path, monkeypatch):
    path = tmp_path / "runtime.sqlite"
    _insert(path, [_host_restart(_at(40), _at(38), "svchost.exe", "Operating System: Upgrade (Planned)", read_at=_at(36)),
                   _host_restart(_at(60 * 30), _at(60 * 30 - 2), "svchost.exe", "old", read_at=_at(60 * 30 - 4))])
    # No store named for the pages (a page rendered in a test or by hand): no block, nothing read.
    monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [])
    restart_notice.forget()
    assert restart_notice.page_restarts() == (0.0, (), ())
    monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [path])
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
    restart_notice.forget()
    hours, [(line, earlier)], quiet = restart_notice.page_restarts()
    assert (hours, earlier, quiet) == (24.0, (), ())
    assert line.startswith(f"{SERVER} 192.0.2.10 - host restarted 1x: host down ") and "old" not in line
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 0.0)
    restart_notice.forget()
    assert restart_notice.page_restarts() == (0.0, (), ())
    restart_notice.forget()


def test_a_lab_restart_its_severity_map_logs_is_no_block_and_the_server_page_gets_only_its_own(tmp_path, monkeypatch):
    # The operator, 2026-12-11: the lab VM's container restart (LOGGING by its severity_map) was in the
    # red block of every page; the block is for the inventory and the server that restarted only.
    path = tmp_path / "runtime.sqlite"
    lab = dataclasses.replace(_host_restart(_at(50), _at(48), "dockerd", "lab", read_at=_at(47)),
                              server_id="LAB-192-0-2-20", ip="192.0.2.20", target_id="LAB-192-0-2-20/host/LAB",
                              status="LOGGING")
    _insert(path, [_host_restart(_at(40), _at(38), "svchost.exe", "Operating System: Upgrade (Planned)", read_at=_at(36)), lab])
    monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [path])
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
    restart_notice.forget()
    hours, [(line, _earlier)], _quiet = restart_notice.page_restarts()
    assert hours == 24.0 and line.startswith(SERVER)
    blocks = restart_notice.server_restart_blocks()
    assert list(blocks) == [SERVER]
    assert 'class="dbo-alert dbo-restarts"' in blocks[SERVER] and "1 server" in blocks[SERVER]
    restart_notice.forget()


def test_a_restart_graded_critical_on_a_target_whose_map_logs_it_is_no_block(tmp_path, estate, monkeypatch):
    # 2.4.0.3: the store holds the grade (CRITICAL) and the target's severity_map lowers its alert to LOGGING; the
    # block is the alert's reminder, so it reads the alert level, as a row the collector lowered was read before.
    path = tmp_path / "runtime.sqlite"
    _insert(path, [_host_restart(_at(40), _at(38), "dockerd", "lab", read_at=_at(36))])
    lab = estate.instance(server_id=SERVER, service_name="MSSQLSERVER")
    estate.db_instances({**lab, "metrics": {"enabled": True, "severity_map": {"CRITICAL": "LOGGING"}}})
    monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [path])
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 24.0)
    restart_notice.forget()
    assert restart_notice.page_restarts() == (24.0, (), ())
    estate.db_instances({**lab, "metrics": {"enabled": True}})
    restart_notice.forget()
    assert len(restart_notice.page_restarts()[1]) == 1
    restart_notice.forget()


def test_only_the_inventory_and_the_server_page_draw_the_restart_block():
    root = Path(__file__).resolve().parents[2] / "dbabrain"
    for name in ("reports/backup_restore_report.py", "reports/index_report.py", "sla/publish.py"):
        assert "restart_notice" not in (root / name).read_text(encoding="utf-8"), name
    for name in ("lib/page_banner.py", "lib/report_pages.py", "db/report_head.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "restart_notice" not in text and "restarts=" not in text, f"{name}: the head is the same for every report"
    assert "restart_block.render(*restart_notice.page_restarts())" in (root / "reports/inventory_report.py").read_text(encoding="utf-8")
    assert "restart_notice.server_restart_blocks()" in (root / "reports/server_report.py").read_text(encoding="utf-8")
    template = (root / "reports/templates/server_report.html").read_text(encoding="utf-8")
    fleet = (root / "reports/templates/inventory_report.html").read_text(encoding="utf-8")
    assert template.index("</header>") < template.index('<div id="restartBlock"></div>') < template.index('id="picker"')
    assert fleet.index("</header>") < fleet.index("__RESTARTS__") < fleet.index("Priority Attention"), "first of the page's own content"
    assert 'getElementById("restartBlock").innerHTML = server.restart || ""' in template

def test_the_window_is_read_from_reports_config_and_nothing_stated_is_no_block(tmp_path):
    (tmp_path / "reports_config.json").write_text('{"restart_notice_hours": 12, "reports": []}', encoding="utf-8")
    assert data_sources.restart_notice_hours(tmp_path) == 12.0
    (tmp_path / "reports_config.json").write_text('{"reports": []}', encoding="utf-8")
    assert data_sources.restart_notice_hours(tmp_path) == 0.0
    # Since P4 the file is read through its model, strict: a number that is not a count of hours is not read
    # as "no block" - the file is refused and says which field.
    (tmp_path / "reports_config.json").write_text('{"restart_notice_hours": -3, "reports": []}', encoding="utf-8")
    with pytest.raises(InvalidConfig, match="restart_notice_hours: Input should be greater than or equal to 0"):
        data_sources.restart_notice_hours(tmp_path)
