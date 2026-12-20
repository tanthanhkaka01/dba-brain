"""Proving a restored database is actually usable — not merely that the restore command returned.

A restore that "succeeded" and left a database nobody can query is the failure this exists to
catch, and every engine has its own version of it: SQL Server leaves databases ``RESTORING`` when a
chain was never recovered, Oracle mounts without opening, PostgreSQL starts in recovery and never
promotes. All three report success at the command that put them there.

So the check is the same question in three dialects: **is it open, and does it answer?** A state
column alone is not enough — a database can read ``ONLINE`` and still refuse a query while it
finishes an upgrade step — so a real statement is run against it.
"""

from __future__ import annotations

import json

from dbabrain.lib import errors, oracle_state, pg_recovery
from dbabrain.lib.declared import declared
import shlex
from typing import Any

from dbabrain.common.hostcmd import parse_host, run


class VerifyError(errors.RequestError):
    """The verification could not be performed. A database that *failed* is a result, not this."""


#: Seconds the transport waits past the check's own limit: the host stops the check first, so it
#: never outlives the call (2026-11-10: a check left behind by a timed-out SSH call became an orphan
#: of the container's PID 1 - postgres - and killing it restarted the instance).
_GRACE_SECONDS = 60


def _consistency_limits(request: dict[str, Any]) -> tuple[int, int]:
    """``(timeout_seconds, jobs)`` the request states for the consistency check, refused when malformed or
    left out (1.518: the request is complete - an hour and one connection were the code's, not the entry's;
    restore-by-id states the entry's ``checkdb_timeout_seconds`` / ``checkdb_jobs``). ``jobs`` is read on
    PostgreSQL only (pg_amcheck --jobs), so only there is it required."""
    timeout = request.get("consistency_timeout_seconds")
    jobs = request.get("consistency_jobs")
    postgresql = str(request.get("db_type") or "").strip().lower() in ("postgresql", "postgres")
    if timeout is None or (jobs is None and postgresql):
        raise VerifyError("With consistency the request states consistency_timeout_seconds"
                          + (" and consistency_jobs" if postgresql else "")
                          + " - the entry's checkdb_timeout_seconds / checkdb_jobs; there is no default.")
    if jobs is None:
        jobs = 1   # not read on this engine
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 60 <= timeout <= 86400:
        raise VerifyError(f"consistency_timeout_seconds must be a whole number from 60 to 86400; got {timeout!r}.")
    if isinstance(jobs, bool) or not isinstance(jobs, int) or not 1 <= jobs <= 16:
        raise VerifyError(f"consistency_jobs must be a whole number from 1 to 16; got {jobs!r}.")
    return timeout, jobs


def _state_timeout(request: dict[str, Any]) -> int:
    """How long the state query (open mode, recovery) may take - the request's, the entry's
    ``verify_timeout_seconds`` (1.518: five minutes were the code's)."""
    value = request.get("timeout_seconds")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise VerifyError(f"timeout_seconds states how long the state query may take, in seconds; got {value!r}.")
    return value


@declared(answers="output_verify_restore")
def verify(request: dict[str, Any]) -> dict[str, Any]:
    """Check restored databases. Returns per-database rows; never raises for a bad verdict."""
    db_type = str(request.get("db_type") or "").strip().lower()
    if request.get("consistency"):
        _consistency_limits(request)   # a malformed or missing limit is refused before anything is reached
    if db_type == "sqlserver":
        return _sqlserver(request)
    if db_type == "oracle":
        return _oracle(request)
    if db_type in {"postgresql", "postgres"}:
        return _postgresql(request)
    raise VerifyError(f"db_type must be sqlserver, oracle or postgresql; got {db_type!r}.")


def _detail(result: dict[str, Any], text: str) -> str:
    """What to tell the reader, including when the command produced nothing.

    A check that cannot reach the database has to say **why**, and the why is often only on stderr:
    ``docker exec`` writing "No such container", ``sudo`` asking for a terminal, ssh refusing. The
    PostgreSQL command redirects ``2>&1`` into its own output and Oracle's does not, so on
    2026-09-19 pointing the check at a container with no Oracle in it, and then at a container that
    does not exist, both answered ``ok=False`` with an **empty detail** — correct, and useless to
    whoever has to fix it.
    """
    if text:
        return text[:200]
    stderr = " ".join(str(result.get("stderr") or "").split())
    if stderr:
        return stderr[:200]
    return f"exit code {result.get('exit_code')}, no output"


def _verdict(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = bool(rows) and all(r.get("ok") for r in rows)
    return {"ok": ok, "databases": rows,
            "checked": len(rows), "failed": sum(1 for r in rows if not r.get("ok"))}


def _sqlserver(request: dict[str, Any]) -> dict[str, Any]:
    target = request.get("target") or {}
    if not str(target.get("host") or "").strip():
        raise VerifyError("target.host is required for sqlserver.")
    wanted = [str(d).strip() for d in (request.get("database_names") or request.get("databases") or [])
              if str(d).strip()]

    from dbabrain.common import db_catalog, sql_run
    from dbabrain.common import hostsql

    connection = hostsql.connect(
        target, statement_timeout_seconds=0,
    )
    rows: list[dict[str, Any]] = []
    try:
        cursor = connection.cursor()
        found = [(str(r["name"]), str(r.get("state") or ""), r.get("recovery_model"))
                 for r in db_catalog.databases(cursor, "sqlserver") if not r.get("is_system")]
        for name, state, recovery in found:
            if wanted and name not in wanted:
                continue
            answered, detail = False, ""
            if state == "ONLINE":
                try:
                    # A real query, not just the state column: a database can read ONLINE and still
                    # refuse one while it finishes an upgrade step.
                    tables = sql_run.query_rows(
                        cursor, f"SELECT COUNT(*) AS n FROM [{name.replace(']', ']]')}].sys.tables")
                    detail = f"{tables[0]['n']} user tables"
                    answered = True
                except Exception as exc:  # noqa: BLE001 - a refusal is the finding.
                    detail = str(exc)[:200]
                if answered and request.get("consistency"):
                    answered, detail = _sqlserver_checkdb(target, name, detail,
                                                          timeout=_consistency_limits(request)[0])
            else:
                detail = f"state is {state}"
            row = {"database_name": name, "state": state, "recovery_model": recovery,
                   "ok": answered, "detail": detail}
            stopped = _sqlserver_restored_to(cursor, name)
            if stopped:
                row["restored_to"] = stopped
            rows.append(row)
    finally:
        connection.close()

    missing = [name for name in wanted if name not in {r["database_name"] for r in rows}]
    for name in missing:
        # Asked about and not there at all - a restore that never created it. Silence here would
        # let an empty check pass for a database that does not exist.
        rows.append({"database_name": name, "state": "ABSENT", "ok": False,
                     "detail": "not present on the instance"})
    return _verdict(rows)


def _sqlserver_restored_to(cursor: Any, name: str) -> dict[str, Any] | None:
    """Where the target ITSELF says this database's last restore stopped (0.39.0, 1.362).

    ``msdb.dbo.restorehistory`` holds a row per RESTORE statement; its newest row for the database is
    the last file that went in: ``stop_at`` is the STOPAT it was given (NULL when none was), and the
    backup set it names says when that backup ended. Both are in the SOURCE instance's clock - a
    backup's header times and STOPAT are - which is the clock a caller compares them in. Open and
    consistent is not the same as *where it was asked to be*: a restore handed its moment in the
    wrong clock stopped seven hours early and passed every other check (1.363).

    ``None`` when the database was never restored here, or msdb would not answer - a reading that
    could not be made is not a verdict.
    """
    from dbabrain.common import sql_run

    literal = str(name).replace("'", "''")
    try:
        found = sql_run.query_rows(
            cursor,
            "SELECT TOP (1) CONVERT(varchar(19), rh.stop_at, 120) AS stop_at, "
            "CONVERT(varchar(19), b.backup_finish_date, 120) AS last_backup_finished, "
            # The same end in UTC, by the source's offset the backup set records (15-minute steps; 127 is
            # unknown) - what dbabrain's store holds a backup's end in (2.0.0, 1.504).
            "CASE WHEN b.time_zone BETWEEN -48 AND 56 THEN CONVERT(varchar(19), "
            "DATEADD(minute, -15 * b.time_zone, b.backup_finish_date), 120) END AS last_backup_finished_utc, "
            "b.type AS last_backup_type, CONVERT(varchar(19), rh.restore_date, 120) AS restored_at "
            "FROM msdb.dbo.restorehistory rh "
            "LEFT JOIN msdb.dbo.backupset b ON b.backup_set_id = rh.backup_set_id "
            f"WHERE rh.destination_database_name = N'{literal}' ORDER BY rh.restore_history_id DESC")
    except Exception:  # noqa: BLE001 - msdb that will not answer leaves the row without it.
        return None
    if not found:
        return None
    kinds = {"D": "full", "I": "diff", "L": "log"}
    row = found[0]
    return {"stop_at": row.get("stop_at") or None,
            "last_backup_finished": row.get("last_backup_finished") or None,
            "last_backup_finished_utc": row.get("last_backup_finished_utc") or None,
            "last_backup_type": kinds.get(str(row.get("last_backup_type") or "").strip().upper(),
                                          str(row.get("last_backup_type") or "") or None),
            "restored_at": row.get("restored_at") or None}


def _sqlserver_checkdb(target: dict[str, Any], name: str, detail: str, *, timeout: int) -> tuple[bool, str]:
    """``DBCC CHECKDB`` on a restored database (1.251, gap G11): open and answering is not the same as
    consistent. The share-driven restore has run it since 0.26.0; a container target had nothing.

    On a connection of its own, bounded by ``timeout`` (the entry's ``checkdb_timeout_seconds``): the
    check of the whole instance runs with no limit, and until 1.4.0 (1.443) so did CHECKDB - the limit
    was validated and then read only by the Oracle and PostgreSQL branches. At the limit the driver
    cancels the statement, SQL Server stops the check, and the database is reported not checked."""
    from dbabrain.common import sql_run
    from dbabrain.common import hostsql

    try:
        connection = hostsql.connect(
            target, statement_timeout_seconds=timeout,
        )
    except Exception as exc:  # noqa: BLE001 - a check that could not start is the finding.
        return False, f"{detail}; DBCC CHECKDB could not connect: {str(exc)[:200]}"
    try:
        sql_run.query_rows(connection.cursor(), f"DBCC CHECKDB([{name.replace(']', ']]')}]) WITH NO_INFOMSGS")
    except Exception as exc:  # noqa: BLE001 - an error from CHECKDB is the finding.
        text = str(exc)
        if "timeout" in text.lower() or "HYT00" in text:
            return False, f"{detail}; DBCC CHECKDB stopped at its limit of {timeout} s (checkdb_timeout_seconds)"
        return False, f"{detail}; DBCC CHECKDB failed: {text[:200]}"
    finally:
        connection.close()
    return True, f"{detail}; DBCC CHECKDB clean"


def _oracle(request: dict[str, Any]) -> dict[str, Any]:
    host = parse_host(request.get("host"))
    # **Which instance.** `sqlplus / as sysdba` connects to whatever ORACLE_SID the login shell
    # happens to carry. One container with one instance is the common shape and it is right by
    # accident; a host with two SIDs is not, and the check would then answer for an instance nobody
    # restored while labelling the row with the one they did. The restore step has always been told
    # the SID (`restore_by_id` passes `oracle_sid`); this one was not, until 2026-09-19.
    sid = str(request.get("oracle_sid") or "").strip()
    prefix = f"ORACLE_SID={shlex.quote(sid)} " if sid else ""
    home = str(request.get("oracle_home") or "").strip()
    if home:
        # On the host itself (2.2.0): an SSH command's shell reads no profile - the home is stated.
        prefix = (f"ORACLE_HOME={shlex.quote(home)} PATH={shlex.quote(home.rstrip('/') + '/bin')}:$PATH " + prefix)
    # The instance's own JSON state (2.2, 1.615), declared in the reference: open_mode used to be found by
    # searching the text for "READ WRITE", and a line of any other output holding those words answered for it.
    result = run(host,
                 "printf %s " + shlex.quote(oracle_state.SCRIPT) + f" | {prefix}sqlplus -s -L / as sysdba",
                 timeout=_state_timeout(request))
    state = oracle_state.read(result["stdout"])
    database = state["database"]
    open_mode = database["open_mode"] if database is not None else None
    # Mounted is exactly the trap: RMAN finished, the instance is up, and the database is not open.
    answered = result["exit_code"] == 0 and open_mode in {"READ WRITE", "READ ONLY"}
    detail = _detail(result, json.dumps(state) if database is not None else " ".join(result["stdout"].split()))
    if answered and request.get("consistency"):
        answered, detail = _oracle_validate(host, prefix, detail, timeout=_consistency_limits(request)[0])
    return _verdict([{"database_name": str(request.get("database_name") or request.get("database") or sid or "instance"),
                      "state": open_mode, "ok": answered, "detail": detail, "oracle_state": state}])


_ORACLE_VALIDATE = "VALIDATE CHECK LOGICAL DATABASE;" + chr(10) + "exit" + chr(10)
_ORACLE_CORRUPT_SQL = ("set heading off feedback off pagesize 0" + chr(10)
                       + "select 'CORRUPT_BLOCKS=' || count(*) from v$database_block_corruption;" + chr(10)
                       + "exit" + chr(10))


def _oracle_validate(host: Any, prefix: str, detail: str, *, timeout: int) -> tuple[bool, str]:
    """RMAN ``VALIDATE CHECK LOGICAL DATABASE`` reads every block, physical and logical, and records
    what it finds in ``v$database_block_corruption`` (1.251, gap G11). Consistent is: RMAN exited 0
    and the view holds no row."""
    validate = run(host, "printf %s " + shlex.quote(_ORACLE_VALIDATE) + f" | {prefix}rman target / 2>&1",
                   timeout=timeout)
    if validate["exit_code"] != 0:
        return False, f"{detail}; RMAN VALIDATE failed: {_detail(validate, ' '.join(validate['stdout'].split())[-300:])}"
    counted = run(host, "printf %s " + shlex.quote(_ORACLE_CORRUPT_SQL) + f" | {prefix}sqlplus -s -L / as sysdba",
                  timeout=300)
    text = " ".join(counted["stdout"].split())
    if "CORRUPT_BLOCKS=0" in text.replace(" ", ""):
        return True, f"{detail}; RMAN VALIDATE clean, no corrupt block"
    return False, f"{detail}; RMAN VALIDATE found corruption: {_detail(counted, text)}"


def _postgresql(request: dict[str, Any]) -> dict[str, Any]:
    host = parse_host(request.get("host"))
    # -U is not optional. psql defaults to the OS user, and `docker exec` runs as root, so the
    # check failed with `FATAL: role "root" does not exist` against a cluster that was perfectly
    # healthy - a verification that reports the verifier's own login problem as the database's.
    user = str(request.get("username") or "postgres").strip()
    # **Which cluster.** With no `-p`, psql takes the default port, which is right for the one
    # cluster inside a container and wrong the moment a host runs two. Stated when the caller knows
    # it, left alone when it does not - the same reasoning as the SQL Server port, found the same
    # day and for the same reason.
    port = str(request.get("port") or "").strip()
    port_option = f"-p {shlex.quote(port)} " if port else ""
    # The state is the query's own JSON object (lib.pg_recovery, 2.2, 1.614): a WARNING on connecting came
    # before a bare `t`, and a cluster still in recovery would have read ACCEPTING.
    command = f"psql -U {shlex.quote(user)} {port_option}-tAXq -c {shlex.quote(pg_recovery.SQL)}"
    result = run(host, command, timeout=_state_timeout(request))
    recovery = pg_recovery.answered(result)
    text = " ".join(((result.get("stderr") or "") + " " + (result["stdout"] or "")).split())
    reached = result["exit_code"] == 0 and recovery is not None
    in_recovery = reached and recovery["in_recovery"] is True
    answered = reached and not in_recovery
    # **A state is only claimed when something answered.** This read
    # `"IN RECOVERY" if in_recovery else "ACCEPTING"`, which has no branch for "the question was
    # never asked": `psql` missing from the container, a role that does not exist, a `sudo` that
    # wanted a terminal — every one of them came back labelled **ACCEPTING**, because the output did
    # not begin with `t`. The verdict was right (`ok: False`) and the word beside it was the
    # opposite of the truth, and the word is what a reader scans. Measured on 2026-09-19 against the
    # store on 192.0.2.115, three ways.
    if not reached:
        state = "NO ANSWER"
    elif in_recovery:
        # Still in recovery is the PostgreSQL version of "restored but not usable": the server is up
        # and refuses writes, and nothing said so.
        state = "IN RECOVERY"
    else:
        state = "ACCEPTING"
    detail = _detail(result, text)
    if answered and request.get("consistency"):
        limit, jobs = _consistency_limits(request)
        answered, detail = _postgresql_amcheck(host, user, port_option, detail, timeout=limit, jobs=jobs)
    return _verdict([{"database_name": str(request.get("database_name") or request.get("database") or "cluster"),
                      "state": state, "ok": answered, "detail": detail,
                      # The server's own answer, as it gave it - booleans and a count, not a word.
                      "recovery": recovery}])


def _postgresql_amcheck(host: Any, user: str, port_option: str, detail: str, *, timeout: int,
                        jobs: int = 1) -> tuple[bool, str]:
    """``pg_amcheck --all`` (PostgreSQL 14+): every table's heap and every B-tree index checked
    (1.251, gap G11). ``--install-missing`` creates the ``amcheck`` extension where a database lacks
    it - this runs on a drill's target, a copy, never on the source. A cluster without the program
    is *not checked*, which fails the check rather than calling it clean."""
    # Found where it is, not only on PATH (0.37.0): the PGDG packages put no /usr/bin wrapper in front
    # of pg_amcheck, and a login shell's PATH does not reach /usr/lib/postgresql/<major>/bin - the
    # store's restore drill (2026-11-10) read "not installed" for a pg_amcheck that was there.
    #
    # The limit is kept ON THE HOST (0.37.0): `timeout` stops pg_amcheck at the deadline and the call
    # waits a minute longer. A check that outlived the call on 2026-11-10 was left running in the
    # container with nobody to read its verdict. --jobs is the entry's checkdb_jobs: the store's 60 GB
    # copy took over an hour on one connection and 47 minutes on four.
    jobs_option = f"--jobs {int(jobs)} " if int(jobs) > 1 else ""
    command = ("AM=$(command -v pg_amcheck || ls -1 /usr/lib/postgresql/*/bin/pg_amcheck /usr/pgsql-*/bin/pg_amcheck "
               "2>/dev/null | sort -V | tail -1); [ -n \"$AM\" ] || { echo PG_AMCHECK_MISSING; exit 3; }; "
               "T=$(command -v timeout); "
               f"${{T:+$T {int(timeout)}}} \"$AM\" -U {shlex.quote(user)} {port_option}{jobs_option}"
               "--all --install-missing --heapallindexed 2>&1; rc=$?; "
               "[ $rc -eq 124 ] && echo PG_AMCHECK_TIMED_OUT; exit $rc")
    result = run(host, command, timeout=int(timeout) + _GRACE_SECONDS)
    text = " ".join(result["stdout"].split())
    if "PG_AMCHECK_MISSING" in text:
        return False, f"{detail}; pg_amcheck is not installed where the cluster runs - not checked"
    if "PG_AMCHECK_TIMED_OUT" in text:
        return False, (f"{detail}; pg_amcheck did not finish within {int(timeout)} s and was stopped - not "
                       "checked (raise the entry's checkdb_timeout_seconds, or its checkdb_jobs)")
    if result["exit_code"] == 0:
        return True, f"{detail}; pg_amcheck clean"
    return False, f"{detail}; pg_amcheck found a problem: {_detail(result, text[-300:])}"
