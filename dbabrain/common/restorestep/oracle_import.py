"""Oracle ``mode: import`` - an export's dump (``EXP_DUMP``) brought back with ``imp`` (2.1).

The 8i databases are backed up open by ``exp``: no RMAN piece, no controlfile, nothing a
``DUPLICATE`` reads. What restores them is the original Import utility, which every later Oracle still
ships to read exactly these files - ``impdp`` cannot. So the drill imports the dump's schemas into a
pluggable database of a newer instance, and proves every table holds the rows ``imp`` said it put there.

**Who logs in.** ``imp`` connects ``/ as sysdba`` with ``ORACLE_PDB_SID`` naming the PDB: the
``DBMS_SET_PDB`` logon trigger every release since 19c carries moves the session into it. No password
is made, typed or handed on (rules R56). Each schema is created ``NO AUTHENTICATION`` - an owner nobody logs in as.

**What it imports.** The schemas the request names (``schemas``: the dump's owners, ``fromuser``),
each under the same name or the one ``into`` gives (``touser``) - never ``full=y`` into a database
that is not a copy of the source: that recreates the source's tablespaces, users and roles in it.
A schema already there is refused unless ``overwrite_existing`` is true, which drops it first.

**The verdict is the log, then the rows.** ``imp`` exits 0 after rows were rejected, so:

1. ``Import terminated unsuccessfully`` - the step fails;
2. any ``IMP-00019`` (a row rejected - most often ORA-12899, a value grown past its column when the
   dump's character set is converted to the target's) - fails: rows of the backup did not arrive;
3. ``with warnings`` - done, the warnings counted and said (a view whose grant names a user the target
   lacks is the common one);
4. then ``COUNT(*)`` of every table it imported, against the rows ``imp`` reported for it - a table that
   differs fails the step.

**Freshness.** Every schema it imports into is created by this step, so a leftover of an earlier run
cannot pass for this one.

**The plain dump** is copied into the container when no volume serves it, and that copy is removed
when the step ends, whatever its outcome - a decrypted backup does not stay where it was read
(rules R57). The host's staging is the workflow's to clear (its step 10).
"""

from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass, field
from typing import Any

from dbabrain.common.hostcmd import DOCKER, parse_host, run
from dbabrain.common.restorestep import FULL, RestoreStepError
from dbabrain.common.restorestep.oracle import IMPORT  # one definition: the mode is the restore step's
from dbabrain.common.restorestep.oracle import HostScript, environment, script_file
from dbabrain.lib.shell import docker_cli

#: The folder of imp's own log, made by mktemp (a random name after this one) and open to nobody else: a fixed name in
#: ``/tmp`` could be a link somebody else put there, written through by the database's owner. A folder, as imp puts a
#: second file beside its log (``<its name>_sys.sql``: the statements it could not run).
_LOG = "/tmp/dbabrain_import"
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")
#: What the step itself writes into the parameter file; a request that names one in ``imp_params`` is
#: refused rather than letting two values race (``imp`` keeps the last).
_OWN_PARAMS = frozenset({"userid", "file", "log", "parfile", "fromuser", "touser", "full", "show", "help",
                         "tables", "indexfile"})

_TABLE = re.compile(r'^\. \. importing (?:table|partition)\s+"([^"]+)"(?::"[^"]+")?\s+(\d+) rows imported', re.M)
_INTO = re.compile(r"^\. importing (\S+?)'s objects into (\S+)", re.M)
_REJECTED = "IMP-00019"
_ERROR = re.compile(r"^((?:IMP|ORA)-\d{5}):?(.*)$", re.M)


def _quoted(name: str, *, what: str) -> str:
    text = str(name or "").strip()
    if not _NAME.match(text):
        raise RestoreStepError(f"{what} {text!r} is not an Oracle name (a letter, then letters, digits, _ $ #).")
    return text.upper()


@dataclass(frozen=True)
class ImportPlan:
    pdb: str
    dump: str
    nls_lang: str
    schemas: tuple[str, ...]
    into: tuple[str, ...]
    tablespace: str
    params: tuple[str, ...]
    overwrite: bool
    #: Character columns made CHAR-length before the rows go in (``length_semantics: CHAR``).
    char_lengths: bool = False


def plan(request: dict[str, Any], paths: list[str]) -> ImportPlan:
    """The request read strictly: everything the import depends on stated, or refused by name."""
    if len(paths) != 1:
        raise RestoreStepError("mode import applies ONE dump (backup_path): an export is one whole file.")
    dump = paths[0]
    pdb = _quoted(request.get("pdb") or "", what="pdb")
    nls = str(request.get("nls_lang") or "").strip()
    if not re.match(r"^[A-Za-z_]+\.[A-Za-z0-9]+$", nls):
        raise RestoreStepError("nls_lang is required: the character set the dump was exported in "
                               "(the backup job's NLS_LANG, e.g. AMERICAN_AMERICA.WE8ISO8859P1) - "
                               "without it imp converts the data from the wrong one.")
    raw = request.get("schemas")
    if not isinstance(raw, list) or not raw:
        raise RestoreStepError("schemas is required: the dump's owners to import (imp fromuser). "
                               "A full=y import is never run into a database that is not the source's copy.")
    schemas = tuple(_quoted(item, what="schema") for item in raw)
    into_raw = request.get("into")
    if into_raw is None:
        into = schemas
    elif not isinstance(into_raw, list) or len(into_raw) != len(schemas):
        raise RestoreStepError("into, when given, names one target schema for each of schemas, in order.")
    else:
        into = tuple(_quoted(item, what="into") for item in into_raw)
    if len(set(into)) != len(into):
        raise RestoreStepError("into names one target schema twice.")
    if any(name in {"SYS", "SYSTEM", "OUTLN", "DBSNMP", "XDB", "CTXSYS", "MDSYS"} for name in into):
        raise RestoreStepError("an Oracle-maintained schema is never an import's target.")
    params: list[str] = []
    for item in request.get("imp_params") or []:
        text = str(item).strip()
        key = text.split("=", 1)[0].strip().lower()
        if "=" not in text or not key:
            raise RestoreStepError(f"imp_params takes key=value items; got {text!r}.")
        if key in _OWN_PARAMS:
            raise RestoreStepError(f"imp_params must not set {key}: the step writes it.")
        if "\n" in text:
            raise RestoreStepError("an imp_params item is one line.")
        params.append(text)
    # Stated by the request (complete - BYTE and USERS were the code's, not the entry's).
    semantics = str(request.get("length_semantics") or "").strip().upper()
    if semantics not in {"BYTE", "CHAR"}:
        raise RestoreStepError(f"length_semantics is BYTE (the dump's own columns) or CHAR; got {semantics!r}.")
    return ImportPlan(pdb=pdb, dump=dump, nls_lang=nls, schemas=schemas, into=into,
                      tablespace=_quoted(request.get("default_tablespace") or "", what="default_tablespace"),
                      params=tuple(params), overwrite=request.get("overwrite_existing") is True,
                      char_lengths=semantics == "CHAR")


def _sql_in_pdb(sql: str, pdb: str) -> HostScript:
    script = ("WHENEVER SQLERROR EXIT SQL.SQLCODE\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 400 TRIMSPOOL ON\n"
              f"ALTER SESSION SET CONTAINER = {pdb};\n{sql}\nEXIT;\n")
    return script_file(script, "step.sql", 'sqlplus -s -L / as sysdba @"$work/step.sql" </dev/null 2>&1')


def prepare_sql(p: ImportPlan, empty: frozenset[str] = frozenset()) -> str:
    """Each target schema made here, by this step - dropped first only when the request says so. A name in
    ``empty`` is a schema already there that holds no object (a run that stopped after making it): it is
    taken as it is, its tablespace and quota stated again - there is nothing in it to keep or to drop."""
    lines = []
    for name in p.into:
        if name in empty and not p.overwrite:
            lines.append(f"ALTER USER {name} DEFAULT TABLESPACE {p.tablespace} QUOTA UNLIMITED ON {p.tablespace};")
            continue
        if p.overwrite:
            lines.append(f"BEGIN EXECUTE IMMEDIATE 'DROP USER {name} CASCADE'; "
                         "EXCEPTION WHEN OTHERS THEN IF SQLCODE != -1918 THEN RAISE; END IF; END;\n/")
        lines.append(f"CREATE USER {name} NO AUTHENTICATION DEFAULT TABLESPACE {p.tablespace} "
                     f"QUOTA UNLIMITED ON {p.tablespace};")
    return "\n".join(lines)


def holds_sql(p: ImportPlan) -> str:
    names = ", ".join(f"'{name}'" for name in p.into)
    # The temp files are read too (the first live drill): the lab PDB's temp01.dbf failed Oracle's verification
    # (ORA-01187) after an earlier DUPLICATE, and imp found out 3.5 GiB of copying later, its rows rejected.
    # Reading dba_temp_files raises the same error, so a broken one is said before anything moves.
    return (f"SELECT 'HOLDS|' || username || '|' || (SELECT COUNT(*) FROM dba_objects o WHERE o.owner = u.username) "
            f"FROM dba_users u WHERE username IN ({names});\nSELECT 'PDB|' || open_mode FROM v$pdbs;\n"
            "SELECT 'TEMP|' || COUNT(*) FROM dba_temp_files;")


#: ``length_semantics: CHAR`` (the first live drill): a pre-9i dump's CREATE TABLE has no BYTE or CHAR, and imp
#: makes its columns BYTE whatever NLS_LENGTH_SEMANTICS says (tried on the lab: the variable set, the columns
#: still B). Into AL32UTF8 a Vietnamese name of 30 characters is more than 30 bytes, and 72 rows of one 8i dump
#: were rejected (ORA-12899). So the import runs twice: the objects without rows or constraints, every
#: character column made CHAR-length and the triggers held off, then the rows with ignore=y and the constraints
#: after them - nothing is deleted between the two.
STRUCTURE_PARAMS = ("rows=n", "constraints=n", "indexes=n")
ROWS_PARAMS = ("rows=y", "ignore=y")


def widen_sql(p: ImportPlan) -> str:
    """Every BYTE-length VARCHAR2 / CHAR column of a table of the target schemas made CHAR-length, and each
    enabled trigger there disabled for the rows - each one named, so :func:`enable_sql` turns back on exactly
    those."""
    names = ", ".join(f"'{name}'" for name in p.into)
    return ("SET SERVEROUTPUT ON SIZE UNLIMITED\nDECLARE\n  widened PLS_INTEGER := 0;\nBEGIN\n"
            "  FOR c IN (SELECT col.owner, col.table_name, col.column_name, col.data_type, col.char_length "
            "FROM dba_tab_columns col JOIN dba_tables t ON t.owner = col.owner AND t.table_name = col.table_name "
            f"WHERE col.owner IN ({names}) AND col.data_type IN ('VARCHAR2', 'CHAR') AND col.char_used = 'B') LOOP\n"
            "    EXECUTE IMMEDIATE 'ALTER TABLE \"' || c.owner || '\".\"' || c.table_name || '\" MODIFY (\"' || "
            "c.column_name || '\" ' || c.data_type || '(' || c.char_length || ' CHAR))';\n"
            "    widened := widened + 1;\n  END LOOP;\n"
            f"  FOR g IN (SELECT owner, trigger_name FROM dba_triggers WHERE owner IN ({names}) "
            "AND status = 'ENABLED') LOOP\n"
            "    EXECUTE IMMEDIATE 'ALTER TRIGGER \"' || g.owner || '\".\"' || g.trigger_name || '\" DISABLE';\n"
            "    DBMS_OUTPUT.PUT_LINE('HELD|' || g.owner || '|' || g.trigger_name);\n  END LOOP;\n"
            "  DBMS_OUTPUT.PUT_LINE('WIDENED|' || widened);\nEND;\n/")


def held_triggers(output: str) -> list[tuple[str, str]]:
    return [(parts[1], parts[2]) for parts in (line.strip().split("|") for line in str(output or "").splitlines())
            if parts[0] == "HELD" and len(parts) == 3]


def enable_sql(held: list[tuple[str, str]]) -> str:
    return "\n".join(f'ALTER TRIGGER "{owner}"."{name}" ENABLE;' for owner, name in held)


def _key(item: str) -> str:
    return item.split("=", 1)[0].strip().lower()


def parfile(p: ImportPlan, phase: tuple[str, ...] = ()) -> str:
    # A key the phase sets replaces the entry's own: imp refuses a key given twice (IMP-00022, the drill's
    # third run - the entry's indexes=n beside the first pass's).
    set_by_phase = {_key(item) for item in phase}
    lines = ['userid="/ as sysdba"', f"file={p.dump}",
             f"fromuser=({','.join(p.schemas)})", f"touser=({','.join(p.into)})",
             *(item for item in p.params if _key(item) not in set_by_phase), *phase]
    return "\n".join(lines) + "\n"


#: Printed first by :func:`import_command`: where imp's own log is. It is kept inside the target when the import fails
#: (the step removed it either way once, and the failure's only record was its last 800 characters) and removed once it
#: is done, so its folder is not the command's own.
_LOG_AT = "DBABRAIN_IMP_LOG_IN="


def import_command(p: ImportPlan, phase: tuple[str, ...] = ()) -> HostScript:
    """imp with the plan's parameter file; ``phase`` comes last, so it wins over the entry's own (imp keeps the
    last value of a key)."""
    return script_file(parfile(p, phase), "imp.par",
                       f"logs=$(mktemp -d {shlex.quote(_LOG)}.XXXXXXXXXX) || exit 1; echo \"{_LOG_AT}$logs\"; "
                       f"export ORACLE_PDB_SID={shlex.quote(p.pdb)} NLS_LANG={shlex.quote(p.nls_lang)}; "
                       'imp parfile="$work/imp.par" log="$logs/imp.log" </dev/null 2>&1')


def imp_output(text: str) -> tuple[str, str]:
    """``(the folder of imp's log, what imp said)`` from :func:`import_command`'s output; no folder when the first line
    names none - it is removed whole, so nothing else is taken for one."""
    lines = str(text or "").splitlines()
    first = lines[0][len(_LOG_AT):].strip() if lines and lines[0].startswith(_LOG_AT) else ""
    named = re.fullmatch(re.escape(_LOG) + r"\.[A-Za-z0-9]{10}", first)
    return first if named else "", "\n".join(line for line in lines if not line.startswith(_LOG_AT))


def errors_said(log: "ImportLog") -> str:
    """Every error code imp printed, with how many times, then its first lines - one line for a refusal."""
    counts = ", ".join(f"{code} x{count}" for code, count in sorted(log.errors.items()))
    return f"{counts}: " + "; ".join(log.first_errors[:3]) if counts else ""


@dataclass
class ImportLog:
    """What ``imp`` said: rows per table (``SCHEMA.TABLE``), rejected rows, errors and its last word."""

    rows: dict[str, int] = field(default_factory=dict)
    rejected: int = 0
    errors: dict[str, int] = field(default_factory=dict)
    first_errors: list[str] = field(default_factory=list)
    ending: str = ""

    @property
    def verdict(self) -> str:
        if "unsuccessfully" in self.ending:
            return "failed"
        if not self.ending:
            return "unfinished"
        return "warnings" if "with warnings" in self.ending else "ok"


def read_log(text: str) -> ImportLog:
    """Pure: ``imp``'s output read line by line, the current owner followed from its ``into`` lines."""
    log = ImportLog()
    owner = ""
    for line in str(text or "").splitlines():
        stripped = line.rstrip()
        into = _INTO.match(stripped)
        if into:
            owner = into.group(2).strip(".").upper()
            continue
        table = _TABLE.match(stripped)
        if table:
            key = f"{owner}.{table.group(1)}" if owner else table.group(1)
            log.rows[key] = log.rows.get(key, 0) + int(table.group(2))
            continue
        error = _ERROR.match(stripped)
        if error:
            code = error.group(1)
            log.errors[code] = log.errors.get(code, 0) + 1
            if code == _REJECTED:
                log.rejected += 1
            if len(log.first_errors) < 10:
                log.first_errors.append(stripped[:300])
            # imp says its last word behind IMP-00000 when it stops before importing anything (the drill's
            # third run, a parameter refused): that is still its last word, not silence.
            said = error.group(2).strip()
            if said.startswith("Import terminated"):
                log.ending = said
            continue
        if stripped.startswith("Import terminated"):
            log.ending = stripped
    return log


def count_sql(rows: dict[str, int]) -> str:
    lines = []
    for key in sorted(rows):
        owner, _, table = key.partition(".")
        quoted = '"' + table.replace('"', '""') + '"'
        lines.append(f"SELECT 'ROWS|{owner}.{table.replace(chr(39), chr(39) * 2)}|' || COUNT(*) FROM \"{owner}\".{quoted};")
    names = ", ".join(sorted({f"'{key.partition('.')[0]}'" for key in rows})) or "''"
    # Compiled before INVALID is counted (the 8i drill): imp leaves its views and triggers uncompiled,
    # and 93 objects read INVALID that compiled clean but for 2 broken in the source itself.
    for owner in sorted({key.partition(".")[0] for key in rows}):
        lines.append(f"BEGIN UTL_RECOMP.RECOMP_SERIAL('{owner}'); END;\n/")
    lines.append(f"SELECT 'INVALID|' || COUNT(*) FROM dba_objects WHERE owner IN ({names}) AND status = 'INVALID';")
    lines.append(f"SELECT 'OBJECTS|' || COUNT(*) FROM dba_objects WHERE owner IN ({names});")
    lines.append(f"SELECT 'FRESH|' || username || '|' || ROUND((SYSDATE - created) * 1440) FROM dba_users "
                 f"WHERE username IN ({names});")
    return "\n".join(lines)


def compare_counts(expected: dict[str, int], output: str) -> dict[str, Any]:
    """Pure: the counts the target answered against the rows ``imp`` reported, table by table."""
    counted: dict[str, int] = {}
    facts: dict[str, Any] = {"invalid_objects": None, "objects": None, "created_minutes_ago": {}}
    for line in str(output or "").splitlines():
        parts = line.strip().split("|")
        if parts[0] == "ROWS" and len(parts) == 3 and parts[2].isdigit():
            counted[parts[1]] = int(parts[2])
        elif parts[0] in {"INVALID", "OBJECTS"} and len(parts) == 2 and parts[1].isdigit():
            facts["invalid_objects" if parts[0] == "INVALID" else "objects"] = int(parts[1])
        elif parts[0] == "FRESH" and len(parts) == 3:
            facts["created_minutes_ago"][parts[1]] = int(parts[2]) if parts[2].lstrip("-").isdigit() else None
    differing = [{"table": key, "imported": rows, "counted": counted.get(key)}
                 for key, rows in sorted(expected.items()) if counted.get(key) != rows]
    return {"tables": len(expected), "rows": sum(expected.values()), "differing": differing, **facts}


def _container_copy(host: Any, dump: str, *, timeout: int) -> tuple[Any, str]:
    """The dump's folder copied into the container when no volume serves it; ``(on_host, copied)``."""
    from dbabrain.common.restorestep.postgresql import _container_mounts, _host_of, _stage_into_container

    if host.runtime != DOCKER:
        return None, ""
    on_host = _host_of(host)
    folder = posixpath.dirname(dump.rstrip("/"))
    staged = _stage_into_container(on_host, host, [folder], _container_mounts(on_host, host.container, sudo=host.sudo),
                                   timeout=timeout)
    return on_host, (staged[0] if staged else "")


def _remove_copy(on_host: Any, host: Any, copied: str) -> str:
    """The copy this step made inside the container, removed - never a mounted folder (``copied`` is
    only ever what ``_stage_into_container`` copied, which skips a path a volume serves)."""
    if not copied or on_host is None:
        return ""
    result = run(on_host, f"{docker_cli(host.sudo)} exec -u 0 {shlex.quote(host.container)} "
                          f"rm -rf {shlex.quote(copied)}", timeout=600)
    return "" if result["exit_code"] == 0 else f"the copy {copied} inside {host.container} was not removed"


def apply_import(level: str, request: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    if level != FULL:
        raise RestoreStepError("an export is one whole dump: mode import has no diff or log step.")
    p = plan(request, paths)
    prepare = prepare_sql(p)
    if request.get("dry_run"):
        return {"db_type": "oracle", "level": level, "mode": IMPORT, "dry_run": True,
                "steps": [{"step": name} for name in ("check", "prepare", "import", "verify")],
                "scripts": {"prepare": prepare, "parfile": parfile(p)}}
    host = parse_host(request.get("host"))
    timeout = request.get("timeout_seconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 60:
        # Stated by the request: the entry's IMP_TIMEOUT_SECONDS - two hours was the code's.
        raise RestoreStepError(f"timeout_seconds states how long the import may run, 60 or more; got {timeout!r}.")
    if host.runtime != DOCKER and not str(request.get("oracle_home") or "").strip():
        # On the host itself an SSH command reads no profile (sqlplus and imp were on no PATH), so whose sqlplus and
        # imp run is the target instance's oracle_home, as for a DUPLICATE - none is looked for.
        raise RestoreStepError("oracle_home is required for an import into Oracle on the host itself - the home "
                               "whose sqlplus and imp run; none is looked for.")
    # The home's bin first on PATH and the SID: the same words a DUPLICATE's commands start with.
    sid_prefix = environment(request)

    def on_target(step: HostScript, limit: int) -> dict[str, Any]:
        return run(host, sid_prefix + step.command, timeout=limit, stdin=step.stdin)

    def kept(logs: str) -> str:
        return (f" - imp's whole log is kept inside the target at {logs}/imp.log (remove the folder once it is read)"
                if logs else " - the target made no folder for imp's log")

    def drop(logs: str) -> None:
        if logs:
            run(host, f"rm -rf {shlex.quote(logs)}", timeout=60)

    checked = on_target(_sql_in_pdb(holds_sql(p), p.pdb), 600)
    out = checked["stdout"] or ""
    if "PDB|READ WRITE" not in out:
        raise RestoreStepError(f"the target PDB {p.pdb} is not open READ WRITE: {out.strip()[-300:]}")
    if "TEMP|" not in out:
        said = "; ".join(line.strip() for line in out.splitlines() if line.strip().startswith("ORA-"))
        raise RestoreStepError(f"the target PDB {p.pdb} cannot read its temp files - imp would reject rows and "
                               f"build nothing that sorts: {said or out.strip()[-300:]}. Give the PDB a temp "
                               "file that opens (a new temporary tablespace made its default), then run again.")
    holds = {parts[1]: int(parts[2]) for parts in (line.strip().split("|") for line in out.splitlines())
             if parts[0] == "HOLDS" and len(parts) == 3 and parts[2].isdigit()}
    empty = frozenset(name for name, count in holds.items() if count == 0)
    holds = {name: count for name, count in holds.items() if count}
    if holds and not p.overwrite:
        said = ", ".join(f"{name} ({count} object(s))" for name, count in sorted(holds.items()))
        raise RestoreStepError(f"the target already has {said} in {p.pdb}; state overwrite_existing true to "
                               "drop it first, or import under other names (into).")

    on_host, copied = _container_copy(host, p.dump, timeout=timeout)
    ran: list[dict[str, Any]] = []
    try:
        prepare = prepare_sql(p, empty)
        made = on_target(_sql_in_pdb(prepare, p.pdb), 600)
        ran.append({"step": "prepare", "exit_code": made["exit_code"], "output_tail": made["stdout"].strip()[-800:]})
        if made["exit_code"] != 0 or "ORA-" in (made["stdout"] or ""):
            raise RestoreStepError(f"oracle prepare failed: {made['stdout'].strip()[-600:]}")
        held: list[tuple[str, str]] = []
        widened = None
        if p.char_lengths:
            shaped = on_target(import_command(p, STRUCTURE_PARAMS), timeout)
            shape_logs, shape_text = imp_output(shaped["stdout"])
            ran.append({"step": "import-structure", "exit_code": shaped["exit_code"],
                        "output_tail": shape_text.strip()[-800:]})
            shape_log = read_log(shape_text)
            if shape_log.verdict in {"failed", "unfinished"}:
                raise RestoreStepError(f"imp's first pass (the objects, no rows) "
                                       f"{'ended unsuccessfully' if shape_log.verdict == 'failed' else 'said no last word'}"
                                       f"{kept(shape_logs)}: {errors_said(shape_log) or shape_text.strip()[-800:]}")
            drop(shape_logs)
            made_wide = on_target(_sql_in_pdb(widen_sql(p), p.pdb), timeout)
            wide_text = made_wide["stdout"] or ""
            held = held_triggers(wide_text)
            ran.append({"step": "char-lengths", "exit_code": made_wide["exit_code"],
                        "output_tail": wide_text.strip()[-800:]})
            found = [line.split("|", 1)[1] for line in wide_text.splitlines() if line.startswith("WIDENED|")]
            if made_wide["exit_code"] != 0 or not found:
                raise RestoreStepError(f"the character columns were not made CHAR-length: {wide_text.strip()[-600:]}")
            widened = int(found[0]) if found[0].strip().isdigit() else None
        try:
            imported = on_target(import_command(p, ROWS_PARAMS if p.char_lengths else ()), timeout)
        finally:
            if held:
                enabled = on_target(_sql_in_pdb(enable_sql(held), p.pdb), 600)
                ran.append({"step": "triggers-on", "exit_code": enabled["exit_code"],
                            "output_tail": (enabled["stdout"] or "").strip()[-400:]})
        logs, text = imp_output(imported["stdout"])
        ran.append({"step": "import", "exit_code": imported["exit_code"], "output_tail": text.strip()[-1500:]})
        log = read_log(text)
        if log.verdict in {"failed", "unfinished"}:
            raise RestoreStepError(f"imp {'ended unsuccessfully' if log.verdict == 'failed' else 'said no last word'}"
                                   f"{kept(logs)}: {errors_said(log) or text.strip()[-800:]}")
        if log.rejected:
            raise RestoreStepError(f"imp rejected {log.rejected} row(s) - the backup's rows did not all arrive"
                                   f"{kept(logs)}: {errors_said(log)}")
        if not log.rows:
            raise RestoreStepError(f"imp imported no table of {', '.join(p.schemas)}: {text.strip()[-400:]}")
        counted = on_target(_sql_in_pdb(count_sql(log.rows), p.pdb), timeout)
        ran.append({"step": "verify", "exit_code": counted["exit_code"], "output_tail": counted["stdout"].strip()[-800:]})
        verify = compare_counts(log.rows, counted["stdout"])
        if verify["differing"]:
            first = verify["differing"][0]
            raise RestoreStepError(f"{len(verify['differing'])} table(s) do not hold the rows imp reported - "
                                   f"{first['table']}: {first['imported']} imported, {first['counted']} counted")
        stale = [name for name in p.into if (verify["created_minutes_ago"].get(name) is None
                                              or verify["created_minutes_ago"][name] > timeout // 60 + 15)]
        if stale:
            raise RestoreStepError(f"{', '.join(stale)} was not created by this import - the schema read is a leftover.")
        drop(logs)
    finally:
        left = _remove_copy(on_host, host, copied)
    return {"db_type": "oracle", "level": level, "mode": IMPORT, "steps": ran, "pdb": p.pdb,
            "schemas": dict(zip(p.schemas, p.into)), "imp_verdict": log.verdict,
            "warnings": {code: count for code, count in sorted(log.errors.items())},
            "first_warnings": log.first_errors, "tables": verify["tables"], "rows": verify["rows"],
            "invalid_objects": verify["invalid_objects"], "objects": verify["objects"],
            "replaced": sorted(holds) if p.overwrite else [],
            **({"char_length_columns": widened, "triggers_held_for_rows": len(held)} if p.char_lengths else {}),
            "staged_into_container": [copied] if copied else [], **({"left": left} if left else {}),
            "note": "imp's rows per table counted again on the target"}


__all__ = ["IMPORT", "ImportLog", "errors_said", "ImportPlan", "apply_import", "compare_counts", "count_sql", "parfile",
           "plan", "prepare_sql", "read_log"]
