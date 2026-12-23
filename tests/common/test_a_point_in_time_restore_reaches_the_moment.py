"""A point-in-time restore reaches the moment that was asked for - on every engine, in any offset.

The point-in-time drill of 2026-09-25 (`/spbot_restore <id> "<moment>"`, marker rows written either
side of the moment on the lab source) found that none of the three engines got there:

* SQL Server refused the statement - `Invalid value specified for STOPAT parameter` (Msg 3217) -
  because the moment went into STOPAT as typed, `+00:00` and all. Behind that, the log chain was cut
  at "finished by the moment", which leaves out the one log that HOLDS the moment: fixed alone,
  STOPAT would have restored to the end of the previous log and reported success.
* PostgreSQL got the data right and then never finished: paused at the target by default, the
  server stayed in recovery and the restore waited its thirty minutes to call it a failure.
* Oracle's `TO_DATE(..., 'YYYY-MM-DD HH24:MI:SS')` refuses an offset.

Under all three, the listings' time window cut every stamp and bound to its first 19 characters -
the offset with it - so a moment typed in +08:00 chose backups eight hours off, and PostgreSQL's
finish times (`stat` prints the host's own +07:00) were seven hours off even with a UTC moment.
"""

from __future__ import annotations

import pytest

from conftest import target_instance

from dbabrain.common.backupfiles import _in_window, _later
from dbabrain.common.restorestep import RestoreStepError, restore_step
from dbabrain.lib.restore import position_chain
from dbabrain.lib.restore.moment import parse_moment, server_clock_text


def _mssql_log(stopat):
    return restore_step("log", {"timeout_seconds": 7200, "recovery_timeout_seconds": 1800, "db_type": "sqlserver", "dry_run": True, "database_name": "APPDB",
                                "backup_paths": ["/b/1.trn", "/b/2.trn"], "with_recovery": True,
                                "stopat": stopat, "target": {"host": "h", "username": "sa", "password": "x"}})


def _statements(result):
    return result.get("statements") or result.get("sql") or []


def test_stopat_carries_no_offset_and_is_in_the_servers_clock():
    last = _statements(_mssql_log("2026-09-25 07:13:40 +08:00"))[-1]

    # The ISO form (0.24.0): SQL Server reads it the same under every login language.
    assert "STOPAT = N'2026-09-24T23:13:40'" in last
    assert "+08" not in last and "+00" not in last


def test_the_same_moment_in_any_offset_gives_the_same_stopat():
    forms = ("2026-09-25 07:13:40 +08:00", "2026-09-24 23:13:40 +00:00", "2026-09-24T23:13:40Z".replace("Z", "+00:00"))
    assert {_statements(_mssql_log(form))[-1] for form in forms} == {_statements(_mssql_log(forms[0]))[-1]}


def test_a_moment_that_cannot_be_read_is_refused_by_name():
    with pytest.raises(RestoreStepError, match="YYYY-MM-DD HH:MM:SS"):
        _mssql_log("yesterday at two")


def test_oracle_until_time_carries_no_offset():
    result = restore_step("full", {"timeout_seconds": 7200, "recovery_timeout_seconds": 1800, "db_type": "oracle", "dry_run": True, "backup_path": "/b/a.bkp",
                                   "backup_location": "/b", "oracle_sid": "FREE", "mode": "duplicate",
                                   "stopat": "2026-09-25 07:13:40 +08:00"})
    # Scripts travel base64-encoded (never as shell text) - read them back.
    import base64
    import re

    text = str(result) + "".join(
        base64.b64decode(blob + "=" * (-len(blob) % 4)).decode("utf-8", "replace")
        for blob in re.findall(r"[A-Za-z0-9+/]{40,}={0,2}", str(result)))

    assert "TO_DATE('2026-09-24 23:13:40', 'YYYY-MM-DD HH24:MI:SS')" in text
    assert "+08:00" not in text
    # Inside a RUN block with the duplicate - outside one RMAN refuses it (RMAN-03031), which is
    # how the drill's point-in-time duplicate failed after the offset was fixed.
    script = text[text.index("SET UNTIL TIME") - 20:]
    assert "RUN {" in script[:40] and script.index("DUPLICATE") < script.index("}")


# --------------------------------------------------------------------------- #
# The listings' window
# --------------------------------------------------------------------------- #
def test_a_bound_with_an_offset_is_compared_in_the_servers_clock():
    files = [{"path": "a", "finished_at": "2026-09-24T22:37:00"},
             {"path": "b", "finished_at": "2026-09-24T23:14:05"}]

    kept = _in_window(files, after=None, before="2026-09-25 07:13:40 +08:00")   # = 23:13:40 UTC

    assert [f["path"] for f in kept] == ["a"], "cut to 19 characters it read 07:13 UTC and kept neither"


def test_a_hosts_local_stat_time_is_read_with_its_offset():
    """`stat -c %y` on a +07:00 lab host: a full taken at 18:35 UTC is BEFORE a 23:02 UTC moment."""
    stamp = "2026-09-25 01:35:12.123456789 +0700"

    assert not _later(stamp, "2026-09-24 23:02:15 +00:00")
    assert server_clock_text("2026-09-25 01:35:12 +0700") == "2026-09-24 18:35:12"


# --------------------------------------------------------------------------- #
# The SQL Server log chain
# --------------------------------------------------------------------------- #
def _row(name, kind, ended, **lsn):
    return {"file_name": name, "file_type": kind, "database_name": "APPDB", "host_path": f"/b/APPDB/{kind}/{name}",
            "verdict": "ok", "state": "present", "backup_ended_at": ended,
            **{f"chain_{key}": str(value) for key, value in lsn.items()}}


FULL = _row("f", "FULL", "2026-09-24T22:00:00Z", first=100, last=200, checkpoint=150)


def _log(path, finished, first, last):
    return _row(path, "LOG", finished, first=first, last=last)


def _logs_to(logs, moment):
    """The logs a restore applies to ``moment``: the one choice's line, read by LSN from the catalog (2.7.0.11 - the
    planner's own reading, ``_read_by_lsn``, is gone; it applies this line)."""
    line = position_chain.choose("sqlserver", [FULL, *logs], [], moment=parse_moment(moment), where=position_chain.SERVER,
                                 root="/b").line_of("APPDB")
    return [item.name for item in line.files if item.kind == "LOG"]


def test_the_log_holding_the_moment_is_in_the_chain():
    logs = [_log("l1", "2026-09-24T22:37:00Z", 100, 300),
            _log("l2", "2026-09-24T23:14:05Z", 300, 400),   # holds 23:13:40
            _log("l3", "2026-09-24T23:29:00Z", 400, 500)]

    assert _logs_to(logs, "2026-09-24 23:13:40 +00:00") == ["l1", "l2"]
    assert _logs_to(logs, "2026-09-25 07:13:40 +08:00") == ["l1", "l2"]


def test_a_moment_at_the_last_logs_end_takes_them_all_and_one_after_it_is_refused():
    """A moment past every log is outside what the backups restore to: the one choice refuses it, saying the range, as
    the copy always has (until 2.7.0.11 the planner alone took every log instead; which is right is the operator's open
    question of 2.7.0.11)."""
    logs = [_log("l1", "2026-09-24T22:37:00Z", 100, 300)]

    assert _logs_to(logs, "2026-09-24 22:37:00 +00:00") == ["l1"]
    with pytest.raises(position_chain.ChainRefused, match="outside what the valid backups restore to"):
        _logs_to(logs, "2026-09-24 23:59:00 +00:00")


# --------------------------------------------------------------------------- #
# PostgreSQL
# --------------------------------------------------------------------------- #
def test_a_postgresql_target_time_promotes_rather_than_pauses():
    from dbabrain.common.restorestep.postgresql import _recovery_config

    config = _recovery_config("/data", "/wal", "2026-09-24 23:02:15 +00:00")

    assert "recovery_target_action = '\"'\"'promote'\"'\"'" in config or "recovery_target_action = 'promote'" in config
    assert "recovery_target_action" not in _recovery_config("/data", "/wal", "")


def test_a_paused_recovery_ends_the_wait_at_once(monkeypatch):
    import dbabrain.common.restorestep.postgresql as pg
    from dbabrain.common.hostcmd import parse_host

    def fake_run(host, command, **kwargs):
        if "State.Status" in command:
            return {"exit_code": 0, "stdout": '{"status":"running","restart_count":0}\n', "stderr": ""}
        return {"exit_code": 0, "stdout": "{\"in_recovery\" : true, \"replay_paused\" : true, \"databases\" : 4}\n", "stderr": ""}

    monkeypatch.setattr(pg, "run", fake_run)
    host = parse_host({"runtime": "docker", "host": "h", "container": "c"})

    with pytest.raises(RestoreStepError, match="PAUSED"):
        pg._wait_for_recovery(pg._host_of(host), host, run_as="postgres", timeout=600)


def _watch(monkeypatch, inspects: list[str], recovery: str):
    import dbabrain.common.restorestep.postgresql as pg
    from dbabrain.common.hostcmd import parse_host

    answers = iter(inspects)

    def fake_run(host, command, **kwargs):
        if "State.Status" in command:
            return {"exit_code": 0, "stdout": next(answers), "stderr": ""}
        if " logs " in command:
            return {"exit_code": 0, "stdout": "FATAL: could not locate a valid checkpoint record", "stderr": ""}
        return {"exit_code": 0, "stdout": recovery, "stderr": ""}

    monkeypatch.setattr(pg, "run", fake_run)
    host = parse_host({"runtime": "docker", "host": "h", "container": "c"})
    return pg._wait_for_recovery(pg._host_of(host), host, run_as="postgres", timeout=600)


def test_an_inspect_that_answered_nothing_is_no_restart(monkeypatch):
    # 2.2, 1.615: "status count" split on a space - an empty first answer made the next real count a restart.
    still = "{\"in_recovery\" : true, \"replay_paused\" : false, \"databases\" : 4}\n"
    done = "{\"in_recovery\" : false, \"replay_paused\" : false, \"databases\" : 4}\n"
    import time as clock

    answers = iter([still, done])
    monkeypatch.setattr(clock, "sleep", lambda _s: None)
    import dbabrain.common.restorestep.postgresql as pg
    from dbabrain.common.hostcmd import parse_host

    inspects = iter(["", '{"status":"running","restart_count":2}'])

    def fake_run(host, command, **kwargs):
        if "State.Status" in command:
            return {"exit_code": 1, "stdout": next(inspects), "stderr": ""}
        return {"exit_code": 0, "stdout": next(answers), "stderr": ""}

    monkeypatch.setattr(pg, "run", fake_run)
    host = parse_host({"runtime": "docker", "host": "h", "container": "c"})

    assert pg._wait_for_recovery(pg._host_of(host), host, run_as="postgres", timeout=600)["in_recovery"] is False


@pytest.mark.parametrize("native", [False, True], ids=["container", "host"])
def test_a_question_the_busy_host_did_not_answer_is_asked_again(monkeypatch, native):
    """Restore run 25956 (2026-12-22): one probe took over 60 s on a busy lab VM and ended the run, while the cluster
    replayed on and opened at the moment asked 25 minutes later."""
    import dbabrain.common.restorestep.postgresql as pg
    from dbabrain.common.hostcmd import HostCommandError, HostCommandTimeout, parse_host

    monkeypatch.setattr(pg.time, "sleep", lambda _s: None)
    silent = iter([HostCommandTimeout("SSH command timed out after 60 seconds on h:22."),
                   HostCommandError("Error reading SSH protocol banner")])

    def fake_run(host, command, **kwargs):
        if "State.Status" in command:
            return {"exit_code": 0, "stdout": '{"status":"running","restart_count":0}\n', "stderr": ""}
        for failure in silent:
            raise failure
        return {"exit_code": 0, "stdout": '{"in_recovery": false, "replay_paused": false, "databases": 4}\n', "stderr": ""}

    monkeypatch.setattr(pg, "run", fake_run)
    if native:
        recovery = pg._wait_for_native_recovery(parse_host({"runtime": "linux", "host": "h"}), port="5442", timeout=600)
    else:
        host = parse_host({"runtime": "docker", "host": "h", "container": "c"})
        recovery = pg._wait_for_recovery(pg._host_of(host), host, run_as="postgres", timeout=600)

    assert recovery["in_recovery"] is False and next(silent, None) is None


def test_a_host_that_never_answers_ends_the_wait_at_its_deadline_and_is_named(monkeypatch):
    import dbabrain.common.restorestep.postgresql as pg
    from dbabrain.common.hostcmd import HostCommandTimeout, parse_host

    monkeypatch.setattr(pg.time, "sleep", lambda _s: None)
    clock = iter(range(0, 10_000, 60))
    monkeypatch.setattr(pg.time, "monotonic", lambda: next(clock))

    def silent(host, command, **kwargs):
        raise HostCommandTimeout("SSH command timed out after 60 seconds on h:22.")

    monkeypatch.setattr(pg, "run", silent)
    host = parse_host({"runtime": "docker", "host": "h", "container": "c"})

    with pytest.raises(RestoreStepError, match="did not finish recovery within 600 s .*not answered - SSH command timed out"):
        pg._wait_for_recovery(pg._host_of(host), host, run_as="postgres", timeout=600)


def test_a_restart_counted_by_docker_ends_the_wait_with_its_state(monkeypatch):
    import time as clock

    monkeypatch.setattr(clock, "sleep", lambda _s: None)
    still = "{\"in_recovery\" : true, \"replay_paused\" : false, \"databases\" : 4}\n"
    with pytest.raises(RestoreStepError, match='stopped while recovering .*"restart_count": 3'):
        _watch(monkeypatch, ['{"status":"running","restart_count":2}', '{"status":"running","restart_count":3}'], still)


def _oracle_scripts(**over):
    import base64
    import re

    request = {"db_type": "oracle", "dry_run": True, "backup_path": "/b/a.bkp",
               "backup_location": "/opt/db_ops/backup/ora_restore_from_249", "oracle_sid": "FREE",
               "mode": "duplicate"}
    request.update(over)
    result = restore_step("full", request)
    return str(result) + "".join(
        base64.b64decode(blob + "=" * (-len(blob) % 4)).decode("utf-8", "replace")
        for blob in re.findall(r"[A-Za-z0-9+/]{40,}={0,2}", str(result)))


def test_oracle_reads_only_its_own_staging_folder():
    """Without the trailing slash RMAN took the location as a prefix and read `..._249ha` too -
    the Data Guard lab's pieces, same DBID - and the point-in-time duplicate died on its logs."""
    for location in ("/opt/db_ops/backup/ora_restore_from_249", "/opt/db_ops/backup/ora_restore_from_249/"):
        text = _oracle_scripts(backup_location=location)

        assert "BACKUP LOCATION '/opt/db_ops/backup/ora_restore_from_249/'" in text
        assert "ora_restore_from_249//" not in text


def test_an_oracle_duplicate_never_resumes_onto_an_earlier_ones_files():
    text = _oracle_scripts(stopat="2026-09-25 07:33:47 +08:00")

    assert "NORESUME" in text
    assert "rm -f $ORACLE_HOME/dbs/arch*.dbf" in text


# --------------------------------------------------------------------------- #
# PostgreSQL's listing: the host's clock, and a staging copy's dates
# --------------------------------------------------------------------------- #
def _pg_listing(monkeypatch, stdout):
    from dbabrain.common.backupfiles import list_backup_files

    monkeypatch.setattr("dbabrain.common.backupfiles.postgresql.run",
                        lambda *a, **k: {"exit_code": 0, "stdout": stdout, "stderr": ""})
    return lambda **request: list_backup_files({"db_type": "postgresql", "timeout_seconds": 300, "path": "/b", **request})


def test_a_postgresql_row_knows_its_finish_in_utc_as_well_as_in_the_hosts_clock(monkeypatch):
    listing = _pg_listing(monkeypatch, "/b/base/20260925T035306Z_FULL|4096|2026-09-25 10:53:07.123 +0700\n")

    row_ = listing()["files"][0]

    assert row_["finished_at"] == "2026-09-25 10:53:07", "the host's clock - retention reads it"
    assert row_["finished_at_utc"] == "2026-09-25 03:53:07"


def test_a_point_in_time_on_a_host_ahead_of_utc_takes_the_newest_full_before_it(monkeypatch):
    """Compared in the host's +07 clock, the full that finished at 18:35 UTC read as 01:35 - after
    a 00:23 UTC moment - and an older full was chosen (the lab drill, 2026-09-25)."""
    listing = _pg_listing(monkeypatch,
                          "/b/base/20260924T135052Z_FULL|1|2026-09-24 20:51:00 +0700\n"
                          "/b/base/20260924T183532Z_FULL|1|2026-09-25 01:35:33 +0700\n"
                          "/b/base/20260925T004713Z_FULL|1|2026-09-25 07:47:14 +0700\n")

    chosen = listing(kinds=["full"], latest=True, before="2026-09-25 08:23:46 +08:00")["files"]

    assert [f["path"].rsplit("/", 1)[-1] for f in chosen] == ["20260924T183532Z_FULL"]


def test_the_postgresql_listing_dates_a_backup_by_its_manifest_not_its_folder():
    """A staged folder is dated by the copy that made it; the manifest keeps the backup's time."""
    import inspect

    from dbabrain.common.backupfiles import postgresql

    assert "backup_manifest" in inspect.getsource(postgresql.list_files)


def test_an_incremental_staged_in_the_same_second_as_its_full_stays_in_the_chain(monkeypatch):
    from types import SimpleNamespace

    from dbabrain.backup_restore import restore_by_id as rbi

    rows = {"full": [{"path": "/s/base/20260925T035306Z_FULL", "kind": "full",
                      "finished_at": "2026-09-25 10:53:22"}],
            "diff": [{"path": "/s/base/20260925T035310Z_INCR", "kind": "diff",
                      "finished_at": "2026-09-25 10:53:22"},
                     {"path": "/s/base/20260925T004716Z_INCR", "kind": "diff",
                      "finished_at": "2026-09-25 10:53:22"}],
            # The WAL the plan reads for its continuity (1.250): nothing listed, nothing judged.
            "log": [{"path": "/s/wal", "kind": "log", "finished_at": "2026-09-25 10:53:22"}]}
    monkeypatch.setattr(rbi, "_list_backup_files", lambda request: {
        "files": [row for kind in request["kinds"] for row in rows[kind]],
        "newest_finished_at": rows[request["kinds"][-1]][-1]["finished_at"]})
    monkeypatch.setattr(rbi, "_visible_dir", lambda job: "/s")
    # Since 2.2.0 (1.592) the chain is the one the copy read by position - the incremental whose INCREMENTAL FROM
    # LSN is this full's start, whatever second each was staged in (held by
    # tests/lib/test_a_restore_copies_the_chain_its_positions_name.py); the plan combines exactly it.
    from conftest import chain_read_by_position

    chain_read_by_position(monkeypatch, ["base/20260925T035306Z_FULL", "base/20260925T035310Z_INCR"], engine="postgresql")
    target_instance(monkeypatch, "postgresql", container_name="c", pg_data_dir="/var/lib/postgresql/18/docker")
    job = SimpleNamespace(restore_timeout_seconds=7200, listing_timeout_seconds=300, recovery_timeout_seconds=1800, verify_timeout_seconds=300, checkdb_timeout_seconds=3600, checkdb_jobs=1, restore_id="R", env={"PG_STAGING": "/var/lib/postgresql/dbabrain_staging"})

    step = rbi._plan_postgresql(job, {}, point_in_time="", host={"runtime": "docker", "container": "c"},
                                data_dir=None)[0]

    assert step["request"]["backup_paths"] == ["/s/base/20260925T035306Z_FULL",
                                               "/s/base/20260925T035310Z_INCR"], \
        "the older chain's incremental is not this full's; the one staged with it is"
