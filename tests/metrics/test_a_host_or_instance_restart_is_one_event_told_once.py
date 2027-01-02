"""A host or database restart is read as one event per start, from what the host and the engine record,
and stored once.

The operator, 2026-12-11: a Windows Server of the estate installed Windows Update and restarted twice in
working hours (down 08:40, up 08:42, down 08:43, up 08:46 +07); Telegram carried "Connection failed" on
metric after metric and nothing said the host restarted, from when to when, by whom. Every restart is
CRITICAL - whether it was planned cannot be read - and a run of 3 or 4 restarts is each one, not only
the last.

* ``HOST_RESTART`` reads the System log on Windows (Kernel-General 12/13, EventLog 6005/6006/6008,
  Kernel-Power 41, User32 1074) and the journal's boots on Linux: one CRITICAL ``event`` row per start
  in the look-back window, keyed by its up time, with down, up, how and who - what is read, never
  guessed. The events below are the shape that host's log held that morning (names made up).
* ``INSTANCE_RESTART`` reads the engine's own start; on SQL Server the error logs give every start of a
  run of restarts while the newest start is fresh.
* Every pass stores what it reads, an event again on every pass for a day; the level report tells each
  event once (2.1.0 - the report side's job, not the collector's).

The scripts run here for real, under PowerShell and bash, against made-up logs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from conftest import metric_run

from dbabrain.lib import restart_events
from dbabrain.metrics import collector
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
WINDOWS = COLLECTORS / "os" / "windows" / "028_os_host_restart.ps1"
LINUX = COLLECTORS / "os" / "linux" / "028_os_host_restart.sh"
SQL_FILES = {
    "sqlserver": COLLECTORS / "sqlserver" / "116_sqlserver_instance_restart.sql",
    "postgresql": COLLECTORS / "postgresql" / "082_postgresql_instance_restart.sql",
    "oracle": COLLECTORS / "oracle" / "121_oracle_instance_restart.sql",
    "mysql_8_9": COLLECTORS / "mysql" / "057_mysql_instance_restart.sql",
    "mariadb_10_plus": COLLECTORS / "mysql" / "057_mariadb_instance_restart.sql",
}
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
BASH = shutil.which("bash")


def _definition(code: str) -> dict:
    return next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"] if m["metric_code"] == code)


def _epoch(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


# ------------------------------------------------------------------------------------------- Windows
def _event(at: str, event_id: int, provider: str, *props: str) -> dict:
    return {"time": at, "id": event_id, "provider": provider, "properties": list(props)}


def _asked(at: str, process: str, reason: str) -> dict:
    # User32 1074: process (machine), machine, reason, code, type, comment, user.
    return _event(at, 1074, "User32", f"{process} (HOST-A)", "HOST-A", reason, "0x80020010", "restart", "",
                  "NT AUTHORITY\\SYSTEM")


TWO_UPDATE_RESTARTS = [
    _asked("2026-12-11T01:38:01Z", r"C:\Windows\system32\svchost.exe", "Operating System: Service pack (Planned)"),
    _event("2026-12-11T01:39:55Z", 6006, "EventLog"),
    _event("2026-12-11T01:40:02Z", 13, "Microsoft-Windows-Kernel-General"),
    _event("2026-12-11T01:42:17Z", 12, "Microsoft-Windows-Kernel-General"),
    _event("2026-12-11T01:42:44Z", 6005, "EventLog"),
    _asked("2026-12-11T01:43:37Z", r"C:\Windows\servicing\TrustedInstaller.exe", "Operating System: Upgrade (Planned)"),
    _event("2026-12-11T01:43:43Z", 6006, "EventLog"),
    _event("2026-12-11T01:43:48Z", 13, "Microsoft-Windows-Kernel-General"),
    _event("2026-12-11T01:46:02Z", 12, "Microsoft-Windows-Kernel-General"),
    _event("2026-12-11T01:46:26Z", 6005, "EventLog"),
]


def _windows(tmp_path: Path, events: list[dict], *, boot: str, now: str = "2026-12-11T02:05:00Z", **env) -> list[dict]:
    if not POWERSHELL:
        pytest.skip("needs PowerShell")
    (tmp_path / "events.json").write_text(json.dumps(events), encoding="utf-8")
    environment = {**os.environ, "OS_RESTART_EVENTS": str(tmp_path / "events.json"), "OS_RESTART_BOOT": boot,
                   "OS_NOW": now, **{k: str(v) for k, v in env.items()}}
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(WINDOWS)], capture_output=True, text=True, timeout=120, env=environment)
    return json.loads(done.stdout)


def test_two_windows_update_restarts_are_two_critical_events_each_naming_who_asked(tmp_path):
    rows = _windows(tmp_path, TWO_UPDATE_RESTARTS, boot="2026-12-11T01:46:00Z")
    events = [r for r in rows if r["metric_unit"] == "event"]
    assert [r["metric_item"] for r in events] == ["restart:2026-12-11T01:42:17Z", "restart:2026-12-11T01:46:02Z"]
    assert {r["status"] for r in events} == {"CRITICAL"}
    first = restart_events.pairs(events[0]["message"])
    assert first["down"] == "2026-12-11T01:40:02Z" and first["down_seconds"] == "135" == events[0]["metric_value"]
    assert first["shutdown"] == "clean"
    assert first["by"].startswith(r"C:\Windows\system32\svchost.exe") and first["user"] == "NT AUTHORITY\\SYSTEM"
    assert first["reason"] == "Operating System: Service pack (Planned)"
    assert restart_events.pairs(events[1]["message"])["by"].startswith(r"C:\Windows\servicing\TrustedInstaller.exe")
    summary = rows[0]
    assert summary["metric_item"] == "boot" and summary["status"] == "OK" and "restarts=2" in summary["message"]


def test_a_windows_clock_that_was_set_after_a_start_makes_no_restart(tmp_path):
    """LastBootUpTime is the wall clock less the up time: five minutes from the log's own start of the same boot, it was a third restart."""
    rows = _windows(tmp_path, TWO_UPDATE_RESTARTS, boot="2026-12-11T01:51:02Z")
    assert [r["metric_item"] for r in rows if r["metric_unit"] == "event"] == ["restart:2026-12-11T01:42:17Z", "restart:2026-12-11T01:46:02Z"]


def test_a_windows_start_the_log_does_not_hold_is_still_told(tmp_path):
    stopped = [*TWO_UPDATE_RESTARTS, _event("2026-12-11T01:58:00Z", 13, "Microsoft-Windows-Kernel-General")]
    rows = _windows(tmp_path, stopped, boot="2026-12-11T02:00:00Z")
    assert "restart:2026-12-11T02:00:00Z" in [r["metric_item"] for r in rows]


def test_a_start_after_an_unexpected_stop_says_so_and_never_invents_who_asked(tmp_path):
    events = [_event("2026-12-11T00:10:00Z", 12, "Microsoft-Windows-Kernel-General"),
              _event("2026-12-11T00:11:00Z", 6008, "EventLog", "08:02:11", "12/11/2026"),
              _event("2026-12-11T00:11:01Z", 41, "Microsoft-Windows-Kernel-Power")]
    rows = _windows(tmp_path, events, boot="2026-12-11T00:10:00Z")
    facts = restart_events.pairs(rows[1]["message"])
    assert facts["shutdown"] == "unexpected" and facts["previous_shutdown"] == "08:02:11 12/11/2026"
    assert facts["down"] == "unknown" and rows[1]["metric_value"] == ""
    assert facts["by"].startswith("not recorded")


def test_a_start_older_than_the_look_back_is_no_event_and_the_window_is_the_stated_setting(tmp_path):
    rows = _windows(tmp_path, TWO_UPDATE_RESTARTS, boot="2026-12-11T01:46:00Z", now="2026-12-12T01:44:00Z")
    assert [r["metric_item"] for r in rows if r["metric_unit"] == "event"] == ["restart:2026-12-11T01:46:02Z"]
    rows = _windows(tmp_path, TWO_UPDATE_RESTARTS, boot="2026-12-11T01:46:00Z", now="2026-12-12T01:44:00Z",
                    OS_RESTART_LOOKBACK_HOURS=48)
    assert len([r for r in rows if r["metric_unit"] == "event"]) == 2


def test_the_current_boot_is_an_event_even_when_the_log_holds_nothing(tmp_path):
    rows = _windows(tmp_path, [], boot="2026-12-11T01:46:00Z")
    assert [r["metric_item"] for r in rows if r["metric_unit"] == "event"] == ["restart:2026-12-11T01:46:00Z"]
    assert "shutdown=unknown" in rows[1]["message"]


# --------------------------------------------------------------------------------------------- Linux
FAKE_JOURNAL = """#!/bin/bash
case "$*" in
  *--list-boots*) cat "$FAKE_BOOTS" ;;
  *"-b 0 -o json"*) printf '%s' "${FAKE_FIRST:-}" ;;
  *"-b old"*) cat "$FAKE_OLD" ;;
  *"-b mid"*) cat "$FAKE_MID" ;;
esac
"""
BOOTS_NEW_FORMAT = """IDX BOOT ID                          FIRST ENTRY                 LAST ENTRY
 -2 old Wed 2026-12-10 01:00:00 UTC Thu 2026-12-11 01:40:02 UTC
 -1 mid Thu 2026-12-11 01:42:17 UTC Thu 2026-12-11 01:43:48 UTC
  0 now Thu 2026-12-11 01:46:02 UTC Thu 2026-12-11 02:04:00 UTC
"""
# systemd before 250: no header, the two entries joined by an em dash.
BOOTS_OLD_FORMAT = """-2 old Wed 2026-12-10 01:00:00 UTC\u2014Thu 2026-12-11 01:40:02 UTC
-1 mid Thu 2026-12-11 01:42:17 UTC\u2014Thu 2026-12-11 01:43:48 UTC
 0 now Thu 2026-12-11 01:46:02 UTC\u2014Thu 2026-12-11 02:04:00 UTC
"""
CLEAN_BY_SUDO = """Dec 11 01:39:58 db1 sudo[812]:    alice : TTY=pts/0 ; PWD=/home/alice ; USER=root ; COMMAND=/usr/sbin/reboot
Dec 11 01:40:01 db1 systemd[1]: Reached target reboot.target - System Reboot.
Dec 11 01:40:02 db1 systemd-journald[300]: Journal stopped
"""
CUT_OFF = """Dec 11 01:43:40 db1 kernel: nvme nvme0: I/O 12 QID 3 timeout
Dec 11 01:43:48 db1 postgres[901]: LOG:  checkpoint complete
"""


def _linux(tmp_path: Path, boots: str | None, *, now: str = "2026-12-11T02:05:00Z",
           btime: str = "2026-12-11T01:46:02Z", **env) -> list[dict]:
    if not BASH:
        pytest.skip("needs bash")
    (tmp_path / "stat").write_text(f"cpu  1 2 3 4\nbtime {_epoch(btime)}\n", encoding="utf-8")
    journal = tmp_path / "journalctl"
    journal.write_bytes(FAKE_JOURNAL.encode("utf-8"))
    journal.chmod(0o755)
    for name, text in (("boots", boots or ""), ("old", CLEAN_BY_SUDO), ("mid", CUT_OFF)):
        (tmp_path / name).write_bytes(text.encode("utf-8"))
    environment = {**os.environ, "OS_NOW_EPOCH": str(_epoch(now)), "OS_PROC_STAT": (tmp_path / "stat").as_posix(),
                   "OS_JOURNALCTL": journal.as_posix(), "OS_BOOT_ID": "now", "FAKE_BOOTS": (tmp_path / "boots").as_posix(),
                   "FAKE_OLD": (tmp_path / "old").as_posix(), "FAKE_MID": (tmp_path / "mid").as_posix(),
                   **{k: str(v) for k, v in env.items()}}
    done = subprocess.run([BASH, LINUX.as_posix()], capture_output=True, text=True, timeout=60, env=environment)
    return json.loads(done.stdout)


@pytest.mark.parametrize("boots", [BOOTS_NEW_FORMAT, BOOTS_OLD_FORMAT], ids=["systemd-250+", "older-systemd"])
def test_each_boot_the_journal_lists_is_an_event_with_how_the_one_before_ended(tmp_path, boots):
    rows = _linux(tmp_path, boots)
    events = [r for r in rows if r["metric_unit"] == "event"]
    assert [r["metric_item"] for r in events] == ["restart:2026-12-11T01:42:17Z", "restart:2026-12-11T01:46:02Z"]
    first, second = (restart_events.pairs(r["message"]) for r in events)
    assert first["down"] == "2026-12-11T01:40:02Z" and first["down_seconds"] == "135"
    assert first["shutdown"] == "clean" and first["by"] == "/usr/sbin/reboot" and first["user"] == "alice"
    assert second["shutdown"].startswith("unexpected") and second["by"].startswith("not recorded")
    assert {r["status"] for r in events} == {"CRITICAL"}


def test_a_journal_this_login_cannot_read_still_gives_the_current_boot_and_says_what_is_missing(tmp_path):
    rows = _linux(tmp_path, None)
    assert [r["metric_item"] for r in rows if r["metric_unit"] == "event"] == ["restart:now"], "by its id: btime moves when the clock is set"
    assert "up=2026-12-11T01:46:02Z" in rows[1]["message"] and "down=unknown" in rows[1]["message"] and "not readable" in rows[1]["message"]
    assert _linux(tmp_path, None, btime="2026-08-10T02:22:30Z")[1:] == []


def test_a_clock_that_was_set_back_makes_no_restart_and_moves_no_boot(tmp_path):
    """192.0.2.115 is set back a minute a day: its page told four restarts for two, and a last boot five minutes early."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = _linux(tmp_path / "a", BOOTS_NEW_FORMAT)
    later = _linux(tmp_path / "b", BOOTS_NEW_FORMAT, btime="2026-12-11T01:44:46Z")
    assert [r["metric_item"] for r in later] == [r["metric_item"] for r in first] and "last_boot=2026-12-11T01:46:02Z" in later[0]["message"]


def test_a_start_the_clock_puts_before_the_stop_has_no_length(tmp_path):
    rows = _linux(tmp_path, BOOTS_NEW_FORMAT.replace("01:42:17", "01:39:06"))
    facts = restart_events.pairs(rows[1]["message"])
    assert rows[1]["metric_value"] == "" and "down_seconds" not in facts and facts["clock"].startswith("set between the two")


def test_the_last_boot_is_the_first_entrys_time_less_the_up_time_then(tmp_path):
    """Right for whichever entry a login sees first: one of its own, an hour after the boot, too."""
    at = _epoch("2026-12-11T02:46:02Z")
    entry = json.dumps({"__REALTIME_TIMESTAMP": f"{at}123456", "__MONOTONIC_TIMESTAMP": "3600000000", "MESSAGE": "x"})
    [boot, event] = _linux(tmp_path, None, now="2026-12-11T03:00:00Z", btime="2026-12-11T01:40:00Z", FAKE_FIRST=entry)
    assert "last_boot=2026-12-11T01:46:02Z" in boot["message"] and boot["metric_value"] == str(_epoch("2026-12-11T03:00:00Z") - _epoch("2026-12-11T01:46:02Z"))
    assert event["metric_item"] == "restart:now"


# ---------------------------------------------------------------------------------------- the engines
def test_each_engine_s_file_states_the_window_its_definition_states_and_writes_a_critical_event():
    # MySQL and MariaDB keep their uptime in different schemas: one engine to dbabrain, a variant each.
    variants = {v["name"] if v["db_type"] == "mysql" else v["db_type"]: v for v in _definition("INSTANCE_RESTART")["variants"]
                if v.get("supported") is not False}
    assert set(variants) == set(SQL_FILES)
    for engine, path in SQL_FILES.items():
        assert variants[engine]["file"] == path.relative_to(COLLECTORS).as_posix()
        text = path.read_text(encoding="utf-8")
        assert variants[engine]["sql_settings"]["lookback_hours"] == 24
        assert re.search(r"(@lookback_hours int = 24;|^\s+24 AS lookback_hours$)", text, re.M), engine
        assert "'restart:'" in text and "'event'" in text and "'CRITICAL'" in text, engine


def test_sql_server_reads_its_error_logs_only_while_the_newest_start_is_fresh_and_never_writes():
    text = SQL_FILES["sqlserver"].read_text(encoding="utf-8")
    assert "DECLARE @errorlog_read_minutes int = 30;" in text
    assert _definition("INSTANCE_RESTART")["variants"][0]["sql_settings"]["errorlog_read_minutes"] == 30
    code = re.sub(r"'[^']*'", "''", re.sub(r"--[^\n]*", "", text))
    assert set(re.findall(r"\bEXEC\s+([\w.]+)", code, re.I)) == {
        "master.dbo.xp_enumerrorlogs", "master.dbo.xp_readerrorlog", "master.sys.sp_enumerrorlogs", "master.sys.sp_readerrorlog"}
    # Only its own table variables are written.
    assert set(re.findall(r"\b(?:INSERT\s+INTO|UPDATE)\s+(\S+)", code, re.I)) <= {"@logs", "@lines", "@events", "@searches"}
    assert not re.search(r"\b(DELETE|DROP|ALTER|CREATE|MERGE|TRUNCATE|BACKUP|RESTORE)\b", code, re.I)


def test_two_starts_within_five_minutes_are_two_restarts():
    """192.0.2.248, 2026-12-11: up at 01:42:48Z and again at 01:46:29Z. Both took the current start's name, and an event is stored once."""
    text = SQL_FILES["sqlserver"].read_text(encoding="utf-8")
    assert "<= 300 AND s.at_ = (SELECT MAX(l.at_) FROM @lines AS l WHERE l.kind = 'start')" in text


def test_sql_server_takes_only_a_shutdown_line_for_the_down_time_never_the_log_s_last_write():
    # The lab, 2026-12-11: a container restart wrote no shutdown line, and the log before had last
    # been written 13 days earlier - read as down 13 days. The last write is told as itself.
    text = SQL_FILES["sqlserver"].read_text(encoding="utf-8")
    assert "COALESCE(stop_line.at_, before_log.last_write)" not in text
    assert re.search(r"^\s*stop_line\.at_,\s*$", text, re.M)
    assert "; last_log=" in text and "down after its last write" in text


def test_the_host_metric_states_its_window_where_the_scripts_read_it():
    definition = _definition("HOST_RESTART")
    assert definition["collector_env"] == {"OS_RESTART_LOOKBACK_HOURS": 24}
    assert "Get-Setting 'OS_RESTART_LOOKBACK_HOURS' 24" in WINDOWS.read_text(encoding="utf-8")
    assert "${OS_RESTART_LOOKBACK_HOURS:-24}" in LINUX.read_text(encoding="utf-8")


# ------------------------------------------------------------------- stored every pass, told once
# Since 2.1.0 (the operator, 2026-12-11: telling an event once is the report side's job) the engine keeps
# no rule of its own about events: every read of the look-back is stored like any read, and the level
# report tells each event once - tests/reports/test_a_restart_is_its_own_critical_message_and_leads_every_page.py.
def _row(item: str, unit: str, at: str) -> MetricResult:
    return MetricResult(target_id="ACME-192-0-2-10/host", server_id="ACME-192-0-2-10", ip="192.0.2.10",
                        db_type="host", db_name="", metric_code="HOST_RESTART", metric_item=item,
                        metric_value="135", metric_unit=unit, status="CRITICAL" if unit == "event" else "OK",
                        importance=5, message="kind=host; up=" + item.split(":", 1)[-1], collected_at=at)


def test_the_engine_keeps_no_rule_of_its_own_about_events():
    assert not hasattr(collector, "_new_events_only")


def test_an_event_read_on_two_passes_is_stored_twice_and_counted_as_one_restart(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    event = "restart:2026-12-11T01:42:17Z"
    store.insert_results(run_id=metric_run(store, 1), results=[
        _row("boot", "summary", "2026-12-11T01:48:00Z"), _row(event, "event", "2026-12-11T01:48:00Z")])
    store.insert_results(run_id=metric_run(store, 1), results=[
        _row("boot", "summary", "2026-12-11T01:50:00Z"), _row(event, "event", "2026-12-11T01:50:00Z")])
    stored = store.fetch_reads(metric_code="HOST_RESTART", target_id="ACME-192-0-2-10/host", items=[event],
                               statuses=["CRITICAL"], reads=5, newer_than="2026-12-11T00:00:00Z")
    assert len(stored) == 2
    now = datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc)
    assert len(restart_events.in_window(stored, hours=24, now=now)) == 1
