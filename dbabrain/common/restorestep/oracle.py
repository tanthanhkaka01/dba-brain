"""Oracle: RMAN is asked to do the work, and the instance lifecycle around it is done here.

RMAN restores from its catalogue, never from a file name a caller hands it, so a piece the target
has not seen is **cataloged** first and RMAN then chooses what to read.

**Two modes, because they answer different questions.** Defaulting to the wrong one is not a
tuning mistake - it either fails outright or restores something nobody asked for:

* ``duplicate`` (**default**) - a *different* instance rebuilds itself from another database's
  backup. ``DUPLICATE ... BACKUP LOCATION`` builds a NEW database with its own DBID and its own
  file paths, which is exactly what a drill wants: the source keeps running and the copy cannot be
  mistaken for it. ``RESTORE DATABASE`` cannot do this - it restores a database into *itself*, so
  it needs a matching DBID and refuses across instances.
* ``restore`` - in-place recovery of a database from its own backups. Same DBID, same instance.

Everything below was learnt by ``assets/restore/oracle/oracle_rman_restore.sh`` the expensive way,
and is repeated here rather than rediscovered:

* **NOMOUNT for duplicate, MOUNT for restore.** DUPLICATE builds its own controlfile and needs the
  instance not to have one; RESTORE needs one mounted.
* **``shutdown abort``, never ``immediate``.** On 2026-08-05 an ``immediate`` stopped at
  ``alter pluggable database all close immediate`` and never returned, and the 02:00 drill hung
  until an operator noticed in the morning - nothing else bounds it, because the entry's timeout
  marks the run row, it does not kill the shell. A restore target is the one instance where a
  graceful shutdown buys nothing.
* **``SET DECRYPTION`` goes OUTSIDE the RUN block.** Inside one, RMAN answers RMAN-03032; verified
  on 23.26.2. Wrapping both in ``RUN{}`` does not help.
* **Success is the banner, not the exit code.** RMAN prints error stacks and still exits 0, so a
  duplicate is believed only when it says ``Finished Duplicate Db``.
* **Scripts travel on stdin.** ``sh -c`` -> ``docker exec`` -> ``sh -lc`` is three chances for a
  shell to eat a ``$``, and ``v$database`` became ``v`` more than once while this was written -
  which reports as ORA-00942 and reads like a broken database rather than a quoting bug. They travelled as
  base64 on the command line, which every login of the host can read, and base64 hides nothing: the script
  holds the backup's passphrase (rules R53).
"""

from __future__ import annotations
from dbabrain.common.backupfiles.oracle import _NLS  # noqa: F401 - one definition, see that module

import json
import re
import shlex
from datetime import datetime, timezone
from typing import Any, NamedTuple

from dbabrain.common.hostcmd import DOCKER, parse_host, run
from dbabrain.common.restorestep import DIFF, FULL, LOG, RestoreStepError, moment_in_server_clock, stated_seconds
from dbabrain.lib.timezone import format_display

DUPLICATE = "duplicate"
RESTORE = "restore"
#: An export's dump brought back with imp (2.1) - see :mod:`.oracle_import`.
IMPORT = "import"
MODES = (DUPLICATE, RESTORE, IMPORT)

_WORK = "/tmp/dbabrain_restore"


class HostScript(NamedTuple):
    """A command and the text it reads on its stdin - what is on the command line, and what must never be."""

    command: str
    stdin: str


def script_file(script: str, name: str, command: str) -> HostScript:
    """``command`` with ``script`` in ``"$work/<name>"``: a folder made for this one command, that only its login can
    open, removed when the command ends - done, failed or stopped by a signal.

    A fixed name in ``/tmp`` was left there after the run, readable by every login, and could be somebody else's file
    before it was this one's."""
    return HostScript(
        f"work=$(mktemp -d {shlex.quote(_WORK)}.XXXXXXXXXX) || exit 1; trap 'rm -rf \"$work\"' EXIT; "
        "trap 'exit 143' HUP INT TERM; "
        f'(umask 077; cat > "$work/{name}") || exit 1; {command}', script)


def _rman(script: str, *, auxiliary: bool) -> HostScript:
    # DUPLICATE ... BACKUP LOCATION restores INTO this instance, so RMAN connects to it as the
    # AUXILIARY; a plain `target /` would be the database being duplicated FROM.
    connect = "auxiliary /" if auxiliary else "target /"
    # The log is a private file of this step, never `log=/dev/stdout`: that opened the session's
    # pipe once more, as RMAN's descriptor 5, and a DUPLICATE restarts the instance inside the session -
    # its 99 background processes inherited it and kept the SSH channel open for hours after RMAN had
    # ended. RMAN's own 0-2 are off the channel too; the step then prints the log and ends with RMAN's
    # exit code, and the instance holds a file nobody waits on.
    return script_file(script, "step.rman",
                       f'export {_NLS}; rman {connect} cmdfile="$work/step.rman" log="$work/rman.log" '
                       '</dev/null >"$work/rman.out" 2>&1; rc=$?; '
                       'cat "$work/rman.log" "$work/rman.out" 2>/dev/null; exit $rc')


def _sqlplus(script: str) -> HostScript:
    return script_file(script, "step.sql",
                       f'export {_NLS}; sqlplus -s -L / as sysdba @"$work/step.sql" </dev/null 2>&1')


def run_step(host: Any, prefix: str, step: HostScript, *, timeout: int) -> dict[str, Any]:
    """``step`` on the host, its command after ``prefix`` and its script on stdin."""
    return run(host, prefix + step.command, timeout=timeout, stdin=step.stdin)


def environment(request: dict[str, Any]) -> str:
    """``export ...; `` for the instance the request names, or nothing (2.2.0).

    Inside a container the image sets ``ORACLE_HOME`` and ``PATH``, and ``sh -lc`` reads the profile. On the host
    itself an SSH command runs in a shell that reads no profile at all: ``sqlplus`` is not found, or - with two
    homes - the wrong one is. ``oracle_home`` puts its ``bin`` first on ``PATH``; ``oracle_sid`` says which
    instance ``/ as sysdba`` reaches."""
    home = str(request.get("oracle_home") or "").strip()
    sid = str(request.get("oracle_sid") or "").strip()
    parts = []
    if home:
        if not home.startswith("/"):
            raise RestoreStepError(f"oracle_home must be an absolute path; got {home!r}.")
        parts.append(f"export ORACLE_HOME={shlex.quote(home)} PATH={shlex.quote(home.rstrip('/') + '/bin')}:$PATH")
    if sid:
        parts.append(f"export ORACLE_SID={shlex.quote(sid)}")
    return "".join(f"{part}; " for part in parts)


def _decryption(request: dict[str, Any]) -> str:
    """``SET DECRYPTION`` for an encrypted backup set, or nothing, said out loud either way.

    Without it an encrypted set fails deep inside with ORA-19913 ("unable to decrypt backup")
    rather than saying a key is missing.
    """
    password = str(request.get("encryption_password") or "")
    if not password:
        return ""
    if "'" in password:
        raise RestoreStepError(
            "encryption_password must not contain a single quote: it is passed to RMAN quoted."
        )
    return f"SET DECRYPTION IDENTIFIED BY '{password}';"


def _step(name: str, run_as: HostScript) -> dict[str, Any]:
    return {"name": name, "run": run_as}


def said_script(script: str, request: dict[str, Any]) -> str:
    """A step's script as a dry run answers it: the line that holds the passphrase is said, not shown."""
    decryption = _decryption(request)
    return script.replace(decryption, "# SET DECRYPTION IDENTIFIED BY: encryption_password, not shown") if decryption else script


def build_steps(level: str, request: dict[str, Any], paths: list[str]) -> list[dict[str, Any]]:
    """Every command this step will run, in order: ``{"name", "run"}``, ``run`` a :class:`HostScript`. Pure - nothing
    is executed."""
    mode = str(request.get("mode") or DUPLICATE).strip().lower()
    if mode not in MODES:
        raise RestoreStepError(f"mode must be one of {', '.join(MODES)}; got {mode!r}.")
    if mode == IMPORT:
        raise RestoreStepError("mode import runs no RMAN step: it is apply()'s, through oracle_import.")
    until = str(request.get("stopat") or "").strip()
    if until:
        # TO_DATE(..., 'YYYY-MM-DD HH24:MI:SS') refuses an offset (ORA-01830), and the moment is read
        # in the database's clock - so it is converted, not passed through as typed.
        until = moment_in_server_clock(until)
    if until and level == FULL and mode == RESTORE:
        raise RestoreStepError(
            "stopat belongs to recovery, not to the restore of the datafiles; ask for it on the "
            "log step, which is where RMAN applies it."
        )
    steps: list[dict[str, str]] = []

    if mode == DUPLICATE:
        if level != FULL:
            raise RestoreStepError(
                "duplicate rebuilds the whole database in one operation - RMAN picks the level 0, "
                "the incrementals and the archived logs itself. There is no separate diff or log "
                "step. Use mode=restore for in-place recovery of an existing database."
            )
        backup_location = str(request.get("backup_location") or "").strip()
        if not backup_location:
            raise RestoreStepError(
                "backup_location is required for a duplicate: RMAN reads the whole set from one "
                "directory, and needs a controlfile autobackup in it to start."
            )
        sid = str(request.get("oracle_sid") or "").strip()
        if not sid:
            raise RestoreStepError("oracle_sid is required: DUPLICATE DATABASE TO <sid>.")

        # ABORT, not IMMEDIATE - see the module docstring. The instance is about to be rebuilt.
        # The archived logs an earlier duplicate restored into $ORACLE_HOME/dbs go with it: media
        # recovery applies a log found there under the expected name, and every gvenzl lab shares
        # the image's DBID and incarnation - so after the Data Guard lab was restored onto this
        # target, ITS arch1_<seq>_<resetlogs>.dbf files would stand in for this source's.
        steps.append(_step("nomount", _sqlplus(
            "WHENEVER SQLERROR CONTINUE\nSHUTDOWN ABORT;\nHOST rm -f $ORACLE_HOME/dbs/arch*.dbf\n"
            "STARTUP NOMOUNT;\nEXIT;\n")))
        # BACKUP LOCATION with a trailing slash: without one RMAN reads it as a PREFIX, and
        # `/opt/db_ops/backup/ora_restore_from_249` also matched `.../ora_restore_from_249ha` - the
        # Data Guard lab's staging, whose pieces have the same DBID (every gvenzl lab carries the
        # image's). A newest-point duplicate survived that by luck; a point-in-time one recovered
        # through the other database's logs and asked for a sequence its own never reached
        # (RMAN-06054, the point-in-time drill).
        #
        # NORESUME: never resume onto datafiles a failed earlier duplicate left - RMAN reuses any
        # with the right DBID ("Using previous duplicated file ... checkpoint SCN 2383489", from
        # the failed attempt that had read the wrong folder). A drill builds from its own backups.
        duplicate = (f"DUPLICATE DATABASE TO {sid}\n"
                     f"  BACKUP LOCATION '{backup_location.rstrip('/')}/'\n"
                     f"  NOFILENAMECHECK\n"
                     f"  NORESUME;\n")
        # SET DECRYPTION outside any RUN block: inside one RMAN answers RMAN-03032. SET UNTIL TIME
        # the other way round - outside one it is RMAN-03031, which is how every point-in-time
        # duplicate failed until 0.23.0 (the point-in-time drill): the plain duplicate never
        # needed a RUN block, so the pair was never in one.
        if until:
            duplicate = (f"RUN {{\n  SET UNTIL TIME \"TO_DATE('{until}', 'YYYY-MM-DD HH24:MI:SS')\";\n"
                         + "".join(f"  {line}\n" for line in duplicate.splitlines()) + "}\n")
        script = f"{_decryption(request)}\n{duplicate}EXIT;\n"
        steps.append(_step("duplicate", _rman(script, auxiliary=True)))
        return steps

    # --- mode=restore: in-place recovery of this database from its own backups ---------------
    if level == FULL:
        steps.append(_step("mount", _sqlplus(
            "WHENEVER SQLERROR CONTINUE\nSHUTDOWN ABORT;\nSTARTUP MOUNT;\nEXIT;\n")))

    lines = [_decryption(request), "RUN {"]
    for path in paths:
        # Idempotent when RMAN already knows the piece, so it is always done: the alternative is
        # asking the caller to know whether this host has seen the file.
        lines.append(f"  CATALOG BACKUPPIECE '{path}';")
    if until:
        lines.append(f"  SET UNTIL TIME \"TO_DATE('{until}', 'YYYY-MM-DD HH24:MI:SS')\";")
    lines.append("  RESTORE DATABASE;" if level == FULL else "  RECOVER DATABASE;")
    lines += ["}", "EXIT;", ""]
    steps.append(_step("restore" if level == FULL else "recover", _rman("\n".join(lines), auxiliary=False)))

    if bool(request.get("with_recovery", False)):
        # RESETLOGS because recovery ended before the end of the redo stream - true of every
        # point-in-time restore and of every restore from a backup set.
        steps.append(_step("open", _sqlplus(
            "WHENEVER SQLERROR EXIT SQL.SQLCODE\nALTER DATABASE OPEN RESETLOGS;\nEXIT;\n")))
    return steps


def _failed(name: str, output: str, exit_code: int) -> bool:
    """Whether a step's own run went wrong. RMAN exits 0 while printing error stacks, so its stack counts too.
    A duplicate is judged by the database it leaves (:func:`_state_wrong`), never by its banner."""
    if name == "duplicate":
        return exit_code != 0
    if name in {"nomount", "mount"}:
        # ORA-01109 ("database not open") is normal when shutting an instance that is already down.
        return exit_code != 0 or ("ORA-" in output and "ORA-01109" not in output)
    return exit_code != 0 or "ORA-" in output or "RMAN-" in output


# --------------------------------------------------------------------------- #
# Why an RMAN step stopped (2.5.0)
# --------------------------------------------------------------------------- #
# Run 21724's duplicate said the last 800 characters of RMAN's output: cut in the middle of a path, ending in
# RMAN-00567 ("could not print some error messages"), with no ORA- line. Read whole, the restore and the
# recovery had finished and `Alter clone database open resetlogs` failed; the cause was in the client trace
# RMAN named, or in the target's alert log, and nothing read either. A failure now says the command RMAN was
# running and the ORA- / RMAN- lines that give the cause - from the output, else the trace RMAN names, else
# the alert log since the step started - and says where it looked when none does.

#: The steps run through ``rman``: theirs is the error stack read here.
_RMAN_STEPS = frozenset({"duplicate", "restore", "recover"})
#: RMAN's frame around an error stack and its "could not print" line: they say a stack follows, never its cause.
_BANNER = frozenset({"RMAN-00571", "RMAN-00569", "RMAN-00567"})
_CODE = re.compile(r"\b((?:ORA|RMAN)-\d{5})\b:?.*")
_TRACE = re.compile(r"RMAN Client Diagnostic Trace file\s*:\s*(\S+)")
_FAILURE_OF = re.compile(r"RMAN-03002: failure of (.+?) command")
#: Printed by the host as the step starts, in the host's own clock: what the alert log is read from.
_STARTED = "DBABRAIN_STEP_STARTED_UTC="
_STARTED_COMMAND = f"date -u +{_STARTED}%Y-%m-%dT%H:%M:%SZ; "
_ALERT_STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?[+-]\d\d:\d\d$")
#: The newest cause lines said - an RMAN stack is a handful; a trace or an alert log can repeat one many times.
_CAUSE_LINES = 12
_READ_LINES = 5000
_DIAG_SQL = ("SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 1000\n"
             "SELECT value FROM v$diag_info WHERE name = 'Diag Trace';\nEXIT;\n")


def cause_lines(text: str) -> list[str]:
    """The ORA- and RMAN- lines of ``text`` that say something - RMAN's banner left out - each once, in order."""
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        found = _CODE.search(raw)
        if found is None or found.group(1) in _BANNER:
            continue
        line = " ".join(found.group(0).split())
        if line not in lines:
            lines.append(line)
    return lines


def rman_command(output: str) -> str:
    """The command RMAN was running when it stopped: the last memory script it printed it was executing, else the
    command RMAN-03002 names; ``""`` when the output says neither."""
    text = str(output or "")
    at = text.rfind("contents of Memory Script:")
    if at >= 0:
        block = text[at:]
        opened, closed = block.find("{"), block.find("\n}")
        if 0 <= opened < closed:
            said = " ".join(line.strip() for line in block[opened + 1:closed].splitlines() if line.strip())
            if said:
                return said if len(said) <= 300 else said[:297] + "..."
    failure = _FAILURE_OF.search(text)
    return f"{failure.group(1)} command" if failure else ""


def step_started(output: str) -> datetime | None:
    """When the step started on the host, as :data:`_STARTED_COMMAND` printed it; ``None`` when it did not."""
    for line in str(output or "").splitlines():
        if line.startswith(_STARTED):
            try:
                return datetime.strptime(line[len(_STARTED):].strip(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
    return None


def without_start(output: str) -> str:
    """The step's output as RMAN wrote it - the start line the host printed ahead of it taken out."""
    return "\n".join(line for line in str(output or "").splitlines() if not line.startswith(_STARTED))


def alert_since(text: str, started: datetime) -> str:
    """The alert log's lines written at or after ``started``: each entry follows its own ISO time line (12c on)."""
    kept: list[str] = []
    keep = False
    for line in str(text or "").splitlines():
        if _ALERT_STAMP.match(line.strip()):
            keep = datetime.fromisoformat(line.strip()) >= started
            continue
        if keep:
            kept.append(line)
    return "\n".join(kept)


def _read(host: Any, command: str, *, timeout: int, stdin: str | None = None) -> tuple[str | None, str]:
    """A file read on the target for the diagnosis: ``(text, "")``, or ``(None, why it could not be)`` - a
    diagnosis that raised would hide the failure it explains."""
    try:
        result = run(host, command, timeout=timeout, stdin=stdin)
    except Exception as exc:  # noqa: BLE001 - said in the failure, never in place of it
        return None, f"could not be read - {type(exc).__name__}: {exc}"[:300]
    if result.get("exit_code") != 0:
        said = " ".join(str(result.get("stderr") or result.get("stdout") or "").split())
        return None, f"could not be read - exit {result.get('exit_code')}: {said}"[:300]
    return str(result.get("stdout") or ""), ""


def _alert_log(host: Any, prefix: str, *, sid: str, started: datetime | None,
               timeout: int) -> tuple[list[str], str]:
    """The cause lines the target's alert log wrote since the step started, and where that log is - read where the
    instance says it writes it (``v$diag_info``), never a path put together here."""
    if started is None:
        return [], "the alert log was not read: when the step started on the host is not known"
    ask = _sqlplus(_DIAG_SQL)
    answer, why = _read(host, prefix + ask.command, timeout=timeout, stdin=ask.stdin)
    folder = next((line.strip() for line in (answer or "").splitlines() if line.strip().startswith("/")), "")
    if not folder:
        said = " ".join((answer or why).split())[:200]
        return [], f"the alert log was not read: the instance named no Diag Trace (v$diag_info) - {said}"
    path = f"{folder.rstrip('/')}/alert_{sid}.log"
    text, why = _read(host, prefix + f"tail -n {_READ_LINES} {shlex.quote(path)}", timeout=timeout)
    if text is None:
        return [], f"the alert log {path} {why}"
    since = format_display(started)
    cause = cause_lines(alert_since(text, started))
    return cause, f"the alert log {path}" + ("" if cause else f" has none since {since}")


def why_rman_stopped(host: Any, prefix: str, output: str, *, sid: str, timeout: int) -> str:
    """The command RMAN was running and the lines that say why it stopped, read from its output, the client trace
    it names, or the alert log since the step started - and, when none says, where it looked."""
    started = step_started(output)
    output = without_start(output).strip()
    command = rman_command(output)
    said = f"RMAN was running: {command}" if command else "RMAN's output names no command it was running"
    cause = cause_lines(output)
    if cause:
        return f"{said} - the cause, from its output: " + " | ".join(cause[-_CAUSE_LINES:])
    banner = sorted({found.group(1) for found in map(_CODE.search, output.splitlines()) if found} & _BANNER)
    looked = [f"its output has only RMAN's banner ({', '.join(banner)})" if banner
              else "its output has no ORA- or RMAN- line"]
    trace = _TRACE.search(output)
    if trace is None:
        looked.append("it names no client trace")
    else:
        path = trace.group(1)
        text, why = _read(host, prefix + f"tail -n {_READ_LINES} {shlex.quote(path)}", timeout=timeout)
        cause = cause_lines(text or "")
        if cause:
            return f"{said} - the cause, from the client trace {path}: " + " | ".join(cause[-_CAUSE_LINES:])
        looked.append(f"the client trace {path} " + (why or "has none"))
    cause, where = _alert_log(host, prefix, sid=sid, started=started, timeout=timeout)
    if cause:
        return f"{said} - the cause, from {where}: " + " | ".join(cause[-_CAUSE_LINES:])
    looked.append(where)
    return f"{said} - no line says why: {'; '.join(looked)}. RMAN's output ends: {output[-300:]}"


def _state_sql() -> HostScript:
    from dbabrain.lib import oracle_state

    return _sqlplus(oracle_state.SCRIPT)


def _state_wrong(name: str, state: dict[str, Any], sid: str) -> str:
    """What is wrong with the state a step left, ``""`` when it is the state the step must leave (2.2).

    The instance's own JSON answer decides: a duplicate was done when RMAN printed "Finished Duplicate Db",
    a banner a localised NLS_LANG hides and which says nothing of the database left behind."""
    instance, database = state.get("instance"), state.get("database")
    if instance is None:
        return "the instance gave no state (v$instance) after the step"
    if name == "nomount":
        return "" if instance["status"] == "STARTED" else f"the instance is {instance['status']}, not STARTED"
    if name in {"mount", "restore", "recover"}:
        return "" if instance["status"] == "MOUNTED" else f"the instance is {instance['status']}, not MOUNTED"
    if name in {"duplicate", "open"}:
        if database is None:
            return "the database gave no state (v$database) after the step"
        if database["open_mode"] != "READ WRITE":
            return f"the database is {database['open_mode']}, not READ WRITE"
        if name == "duplicate" and sid and database["name"].upper() != sid.upper():
            return f"the open database is {database['name']}, not {sid.upper()}"
    return ""


def _target_holds(host: Any, request: dict[str, Any], *, mode: str, timeout: int) -> dict[str, Any]:
    """What the target database holds before RMAN replaces it, in one sentence - or the refusal.

    A ``duplicate`` rebuilds the whole database of the target instance; a ``restore`` writes the
    datafiles of the database it runs in. Either way what was there is gone, so without
    ``overwrite_existing: true`` the step goes on only when the database is open and no schema of its
    own owns a segment - and stops when it holds user data or cannot say (:mod:`.target_holds`).
    """
    from dbabrain.common.restorestep import target_holds

    overwrite = request.get("overwrite_existing") is True
    sid = str(request.get("oracle_sid") or "").strip()
    result = run_step(host, environment(request), _sqlplus(target_holds.oracle_script()), timeout=timeout)
    holds = target_holds.read_oracle(result.get("stdout") or "", sid)
    if not overwrite and not (holds.read and holds.empty):
        raise RestoreStepError(target_holds.refusal("oracle", holds)
                               + (" (mode restore recovers a database in place: its own files are replaced)"
                                  if mode == RESTORE else ""))
    return target_holds.answer(holds, overwrite=overwrite)


def apply(level: str, request: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    mode = str(request.get("mode") or DUPLICATE).strip().lower()
    if mode == IMPORT:
        # Not RMAN at all: an export's dump, read by imp into a pluggable database (2.1).
        from dbabrain.common.restorestep.oracle_import import apply_import

        return apply_import(level, request, paths)
    steps = build_steps(level, request, paths)
    if request.get("dry_run"):
        return {"db_type": "oracle", "level": level, "mode": mode, "dry_run": True,
                # Objects like a run's steps: one array, one item kind.
                "steps": [{"step": s["name"]} for s in steps],
                # What each step's sqlplus or rman is given to read; how it is started is this module's own.
                "scripts": {s["name"]: said_script(s["run"].stdin, request) for s in steps}}

    host = parse_host(request.get("host"))
    if host.runtime != DOCKER and not str(request.get("oracle_home") or "").strip():
        # On the host itself an SSH command reads no profile: which sqlplus and rman run is the entry's word.
        raise RestoreStepError("oracle_home is required for a restore onto Oracle on the host itself - the home "
                               "whose sqlplus and rman run; none is looked for.")
    timeout = stated_seconds(request, "timeout_seconds", what="how long RMAN may run")
    # RMAN reads the backup location INSIDE the container. A path copied to the host and served by
    # no volume there is not visible to it: "RMAN-05579: CONTROLFILE backup not found" for a folder
    # sitting on the host in plain sight (the lab drill). The old shell script staged it
    # (stage_into_target); these primitives did not - PostgreSQL learnt the same lesson first, and
    # its staging is the one rule both engines now follow: served by a mount -> nothing to do;
    # otherwise copied in, replacing a previous copy rather than reusing it.
    # Whether this restore may replace the target's database - the entry's word, true or nothing
    # (0.39.0). Until then the step never read it: SHUTDOWN ABORT, then RMAN wrote over
    # whatever the instance held. Asked of the full level only - the one that replaces the datafiles -
    # and before anything is staged or the instance is touched, so a refused restore leaves the
    # target as it was.
    held = None
    if level == FULL:
        held = _target_holds(host, request, mode=mode, timeout=min(timeout, 600))
    staged: list[str] = []
    backup_location = str(request.get("backup_location") or "").strip()
    if host.runtime == DOCKER and mode == DUPLICATE and backup_location:
        from dbabrain.common.restorestep.postgresql import (
            _container_mounts, _host_of, _stage_into_container)

        on_host = _host_of(host)
        staged = _stage_into_container(on_host, host, [backup_location],
                                       _container_mounts(on_host, host.container, sudo=host.sudo), timeout=timeout)
    ran: list[dict[str, Any]] = []
    prefix = environment(request)
    from dbabrain.lib import oracle_state

    sid = str(request.get("oracle_sid") or "").strip()
    for step in steps:
        rman = step["name"] in _RMAN_STEPS
        # An RMAN step starts by printing the host's clock: the alert log a failure is read from begins there.
        result = run_step(host, prefix + (_STARTED_COMMAND if rman else ""), step["run"], timeout=timeout)
        output = result["stdout"]
        if _failed(step["name"], without_start(output), result["exit_code"]):
            ran.append({"step": step["name"], "exit_code": result["exit_code"],
                        "output_tail": without_start(output).strip()[-1500:], "state": None})
            raise RestoreStepError(f"oracle {step['name']} failed: "
                                   + (why_rman_stopped(host, prefix, output, sid=sid, timeout=min(timeout, 300))
                                      if rman else output.strip()[-800:]))
        output = without_start(output)
        state = oracle_state.read(run_step(host, prefix, _state_sql(), timeout=min(timeout, 300))["stdout"])
        ran.append({"step": step["name"], "exit_code": result["exit_code"],
                    "output_tail": output.strip()[-1500:], "state": state})
        wrong = _state_wrong(step["name"], state, sid)
        if wrong:
            raise RestoreStepError(f"oracle {step['name']} failed: {wrong} - the instance answered "
                                   f"{json.dumps(state)}; RMAN's output ends: {output.strip()[-600:]}")

    return {"db_type": "oracle", "level": level, "mode": mode, "steps": ran,
            "cataloged": paths if mode == RESTORE else [],
            "backup_location": str(request.get("backup_location") or "") or None,
            "staged_into_container": staged,
            "target_held": held,
            "stopat": str(request.get("stopat") or "") or None,
            "note": ("RMAN chose which pieces to read from the backup location"
                     if mode == DUPLICATE else "pieces were cataloged; RMAN selected what to read")}
