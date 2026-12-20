"""An Oracle export's dump is restored with imp, and the rows it brought back are counted (G-26, 2.1).

The 8i databases are backed up open by `exp` (1.513): a dump, no RMAN piece - nothing a DUPLICATE reads. What
brings them back is the original Import utility, which every later Oracle still ships for exactly these files.
These hold the import: the dump chosen from the catalog by the same rule the copy uses, the schemas imported
by name and never `full=y`, no password made or handed on, every verdict read from imp's own words - its last
line, a rejected row - and every table counted again on the target against the rows imp said it put there.
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from conftest import target_instance
from dbabrain.common.restorestep import RestoreStepError
from dbabrain.common.restorestep import oracle_import as I
from dbabrain.lib.restore import oracle_chain
from dbabrain.lib.restore import stated as S

DUMP = "/opt/db_ops/backup/restore_from_lab_8i/ORCL_FULL_20261207_150000Z.dmp"

#: imp's own output, shaped as an 8i dump read by a 23ai imp prints it.
LOG = """Import: Release 23.0.0.0.0 - Production on Tue Dec 9 02:00:00 2026
Export file created by EXPORT:V08.01.07 via conventional path
import done in AL32UTF8 character set and AL16UTF16 NCHAR character set
export server uses WE8ISO8859P1 NCHAR character set (possible ncharset conversion)
. importing APPOWNER's objects into APPOWNER
. . importing table                       "EMPLOYEE"       1200 rows imported
. . importing table                         "PAYROLL"      3400 rows imported
. . importing partition          "ATTEND":"P2026"          10 rows imported
. . importing partition          "ATTEND":"P2025"          15 rows imported
IMP-00041: Warning: object created with compilation warnings
 "CREATE FORCE VIEW "APPOWNER"."V_PAY" ..."
Import terminated successfully with warnings.
"""


def _plan(**over):
    request = {"pdb": "FREEPDB1", "schemas": ["APPOWNER"], "nls_lang": "AMERICAN_AMERICA.WE8ISO8859P1",
               "default_tablespace": "USERS", "length_semantics": "BYTE", **over}
    return I.plan(request, [DUMP])


# --------------------------------------------------------------------------- #
# imp's words
# --------------------------------------------------------------------------- #
def test_the_rows_are_read_per_table_under_the_owner_they_went_into():
    log = I.read_log(LOG)

    assert log.rows == {"APPOWNER.EMPLOYEE": 1200, "APPOWNER.PAYROLL": 3400, "APPOWNER.ATTEND": 25}
    assert log.verdict == "warnings" and log.errors == {"IMP-00041": 1} and log.rejected == 0


def test_a_rejected_row_is_counted_and_the_last_line_decides_the_verdict():
    rejected = LOG.replace("IMP-00041: Warning: object created with compilation warnings",
                           "IMP-00019: row rejected due to ORACLE error 12899\nIMP-00003: ORACLE error 12899 encountered")
    assert I.read_log(rejected).rejected == 1
    assert I.read_log(LOG.replace("successfully with warnings", "unsuccessfully")).verdict == "failed"
    assert I.read_log(LOG.rsplit("Import terminated", 1)[0]).verdict == "unfinished"
    assert I.read_log(LOG.replace("with warnings", "without warnings")).verdict == "ok"


def test_a_table_imp_counted_otherwise_than_the_target_is_named():
    counted = "ROWS|APPOWNER.EMPLOYEE|1200\nROWS|APPOWNER.PAYROLL|3399\nROWS|APPOWNER.ATTEND|25\nINVALID|1\nOBJECTS|40\nFRESH|APPOWNER|2\n"
    said = I.compare_counts(I.read_log(LOG).rows, counted)

    assert said["differing"] == [{"table": "APPOWNER.PAYROLL", "imported": 3400, "counted": 3399}]
    assert (said["tables"], said["rows"], said["invalid_objects"]) == (3, 4625, 1)
    assert said["created_minutes_ago"] == {"APPOWNER": 2}


# --------------------------------------------------------------------------- #
# The request
# --------------------------------------------------------------------------- #
def test_no_password_is_made_and_the_schemas_are_named_never_full():
    plan = _plan(imp_params=["buffer=10485760", "grants=n"])
    par = I.parfile(plan)

    assert 'userid="/ as sysdba"' in par and "fromuser=(APPOWNER)" in par and "touser=(APPOWNER)" in par
    assert "full" not in par and "password" not in par.lower()
    assert "NO AUTHENTICATION" in I.prepare_sql(plan) and "DROP USER" not in I.prepare_sql(plan)
    assert "ORACLE_PDB_SID=FREEPDB1" in I.import_command(plan)


def test_a_schema_is_dropped_first_only_on_the_entry_s_word():
    assert "DROP USER APPOWNER CASCADE" in I.prepare_sql(_plan(overwrite_existing=True))


@pytest.mark.parametrize("over, refused", [
    ({"nls_lang": ""}, "nls_lang is required"),
    ({"schemas": []}, "schemas is required"),
    ({"imp_params": ["full=y"]}, "must not set full"),
    ({"imp_params": ["userid=system/x"]}, "must not set userid"),
    ({"into": ["SYSTEM"]}, "Oracle-maintained"),
    ({"into": ["A", "B"]}, "one target schema for each"),
    ({"pdb": "x; drop"}, "not an Oracle name"),
])
def test_a_request_that_would_import_the_wrong_thing_is_refused(over, refused):
    with pytest.raises(RestoreStepError, match=refused):
        _plan(**over)


# --------------------------------------------------------------------------- #
# The step, against a target that answers by the command it is sent
# --------------------------------------------------------------------------- #
@pytest.fixture
def target(monkeypatch):
    seen = {"commands": [], "holds": "", "counted": "ROWS|APPOWNER.EMPLOYEE|1200\nROWS|APPOWNER.PAYROLL|3400\n"
            "ROWS|APPOWNER.ATTEND|25\nINVALID|0\nOBJECTS|40\nFRESH|APPOWNER|1\n", "removed": []}

    def run(_host, command, timeout=0):
        seen["commands"].append(command)
        if "imp parfile" in command:
            return {"exit_code": 0, "stdout": seen.get("log", LOG), "stderr": ""}
        if "printf %s " not in command:
            return {"exit_code": 0, "stdout": "", "stderr": ""}
        decoded = I.base64.b64decode(command.split("printf %s ", 1)[1].split(" ", 1)[0].strip("'")).decode()
        if "HOLDS|" in decoded:
            return {"exit_code": 0, "stdout": "PDB|READ WRITE\n" + seen.get("temp", "TEMP|1\n") + seen["holds"],
                    "stderr": ""}
        if "ROWS|" in decoded:
            return {"exit_code": 0, "stdout": seen["counted"], "stderr": ""}
        if "WIDENED|" in decoded:
            return {"exit_code": 0, "stdout": seen.get("widen", "WIDENED|0\n"), "stderr": ""}
        return {"exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(I, "run", run)
    monkeypatch.setattr(I, "parse_host", lambda raw: SimpleNamespace(runtime="docker", container="ora", sudo=False))
    monkeypatch.setattr(I, "_container_copy", lambda host, dump, timeout: ("on-host", "/opt/db_ops/backup/restore_from_lab_8i"))
    monkeypatch.setattr(I, "_remove_copy", lambda on_host, host, copied: seen["removed"].append(copied) or "")
    return seen


_REQUEST = {"pdb": "FREEPDB1", "schemas": ["APPOWNER"], "nls_lang": "AMERICAN_AMERICA.WE8ISO8859P1", "host": {},
            # Stated by every request (1.518) - the entry's IMP_* values.
            "default_tablespace": "USERS", "length_semantics": "BYTE", "timeout_seconds": 7200}


def test_an_import_whose_every_table_counts_true_is_done_and_its_copy_removed(target):
    answer = I.apply_import("full", dict(_REQUEST), [DUMP])

    assert (answer["tables"], answer["rows"], answer["imp_verdict"]) == (3, 4625, "warnings")
    assert answer["warnings"] == {"IMP-00041": 1}
    assert target["removed"] == ["/opt/db_ops/backup/restore_from_lab_8i"]


def test_a_table_short_of_its_rows_fails_the_restore_and_the_copy_still_goes(target):
    target["counted"] = target["counted"].replace("3400", "3000")
    with pytest.raises(RestoreStepError, match="PAYROLL: 3400 imported, 3000 counted"):
        I.apply_import("full", dict(_REQUEST), [DUMP])
    assert target["removed"], "the plain dump inside the container is removed whatever the outcome"


def test_a_schema_already_there_is_refused_before_anything_is_copied(target):
    target["holds"] = "HOLDS|APPOWNER|12\n"
    with pytest.raises(RestoreStepError, match="already has APPOWNER"):
        I.apply_import("full", dict(_REQUEST), [DUMP])
    assert not any("imp parfile" in c for c in target["commands"]) and not target["removed"]


def test_a_schema_not_created_by_this_run_is_a_leftover(target):
    target["counted"] = target["counted"].replace("FRESH|APPOWNER|1", "FRESH|APPOWNER|9000")
    with pytest.raises(RestoreStepError, match="not created by this import"):
        I.apply_import("full", dict(_REQUEST), [DUMP])


def test_an_export_has_no_diff_or_log_step():
    with pytest.raises(RestoreStepError, match="no diff or log"):
        I.apply_import("log", dict(_REQUEST), [DUMP])


# --------------------------------------------------------------------------- #
# Which dump - the catalog's newest export, by the rule the copy uses
# --------------------------------------------------------------------------- #
_RUNS = [{"backup_run_id": 1, "ended_at": "2026-12-03T15:00:00Z"}, {"backup_run_id": 2, "ended_at": "2026-12-07T15:27:00Z"},
         {"backup_run_id": 3, "ended_at": "2026-12-08T02:00:00Z"}]
_FILES = [{"backup_run_id": 1, "file_name": "ORCL_FULL_1.dmp", "file_type": "EXP_DUMP"},
          {"backup_run_id": 1, "file_name": "ORCL_FULL_1.log", "file_type": "OTHER"},
          {"backup_run_id": 2, "file_name": "ORCL_FULL_2.dmp", "file_type": "EXP_DUMP"}]


def test_the_newest_export_is_chosen_and_a_run_without_a_dump_is_passed_over():
    chosen = oracle_chain.choose_export(_RUNS, _FILES, server_id="SRV")

    assert chosen.pieces == ("ORCL_FULL_2.dmp",) and chosen.reaches_run_id == 2


def test_a_moment_takes_the_newest_dump_already_taken_by_then():
    chosen = oracle_chain.choose_export(_RUNS, _FILES, point_in_time=datetime(2026, 12, 5))
    assert chosen.pieces == ("ORCL_FULL_1.dmp",)
    with pytest.raises(oracle_chain.ChainNotRecorded, match="no finished export"):
        oracle_chain.choose_export(_RUNS, _FILES, point_in_time=datetime(2026, 12, 1), server_id="SRV")


# --------------------------------------------------------------------------- #
# The entry
# --------------------------------------------------------------------------- #
def _entry(**over) -> dict:
    from conftest import stated, whole

    entry = {"restore_id": "ORA8I_TO_LAB_IMP", "db_type": "oracle", "server_id": "SRC", "target_server_id": "TGT",
             "backup_dir": "D:\\ORABK", "script": "oracle", "target_backup_dir": "/opt/db_ops/staging/imp",
             "source_backup_host_dir": "D:\\ORABK", "cleanup_retention": 7200,
             "time_window": {"from_hour": 0, "to_hour": 23}, "overwrite_existing": False, "action": "restore",
             "restore_from": "repository", "oracle_restore_method": "imp",
             "env": {"IMP_PDB": "FREEPDB1", "IMP_SCHEMAS": "APPOWNER",
                     "NLS_LANG": "AMERICAN_AMERICA.WE8ISO8859P1"}}
    entry.update(over)
    stated(entry)
    return whole("restore_entry", entry)


def _load(tmp_path, entry):
    from dbabrain.backup_restore.restore_script import load_script_restores

    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"restores": [entry]}}), encoding="utf-8")
    jobs = load_script_restores(path, strict=True)
    return jobs[0] if jobs else jobs.unusable


def test_an_import_entry_loads_and_states_everything(tmp_path):
    job = _load(tmp_path, _entry())
    assert job.oracle_restore_method == "imp" and job.unstated == ()


@pytest.mark.parametrize("over, refused", [
    ({"env": {"IMP_PDB": "FREEPDB1"}}, "IMP_SCHEMAS, NLS_LANG"),
    ({"restore_from": "server"}, "state restore_from repository"),
    # A value outside the enum is the entry's model's to refuse since P4, in its own words.
    ({"oracle_restore_method": "datapump"}, "oracle_restore_method: Input should be 'rman' or 'imp'; got 'datapump'"),
])
def test_an_import_entry_that_leaves_its_import_to_chance_is_refused(tmp_path, over, refused):
    with pytest.raises(ValueError, match=refused):
        _load(tmp_path, _entry(**over))
    # Switched off, it runs nothing: kept out with its reason, the file's other entries untouched.
    assert refused in json.dumps(_load(tmp_path, _entry(active=False, **over)))


def test_every_oracle_entry_states_how_it_restores_and_an_old_one_ran_rman():
    entry = {"db_type": "oracle"}
    record = {"db_type": "oracle"}
    S.state_record(record, kind=S.SCRIPT_RESTORE)
    assert record["oracle_restore_method"] == "rman"
    assert "oracle_restore_method" in S.unstated(entry, kind=S.SCRIPT_RESTORE)
    assert "oracle_restore_method" not in S.unstated({"db_type": "postgresql"}, kind=S.SCRIPT_RESTORE)


def test_the_plan_imports_the_dump_the_copy_chose(monkeypatch, tmp_path):
    from dbabrain.backup_restore import restore_by_id

    job = _load(tmp_path, _entry())
    catalog = SimpleNamespace(oracle_chain_rows=lambda server_id: (_RUNS, _FILES))
    monkeypatch.setattr(restore_by_id, "_locked", lambda: False)
    target_instance(monkeypatch, container_name="ora")
    [step] = restore_by_id._plan_oracle(job, {}, point_in_time="", host={"runtime": "docker"}, data_dir=tmp_path,
                                        catalog=catalog)

    request = step["request"]
    assert step["op"] == "restore-full" and request["mode"] == "import"
    assert request["backup_path"] == "/opt/db_ops/staging/imp/ORCL_FULL_2.dmp"
    assert (request["pdb"], request["schemas"], request["overwrite_existing"]) == ("FREEPDB1", ["APPOWNER"], False)
    assert "imp of the export ORCL_FULL_2.dmp into FREEPDB1 (APPOWNER)" in restore_by_id._plan_summary([step])


def test_a_dry_run_says_the_import_s_steps_and_where_it_lands_never_a_duplicate_s(tmp_path):
    """The first live drill, 2026-12-09: the import entry's dry run listed RMAN DUPLICATE and VALIDATE, and said it
    would lay down the whole instance - steps the run does not take, about a target it does not replace. Since 2.5.0
    (2.2.0.5) a dry run says the rows of its kind's list in the store, each named from its plan."""
    from dbabrain.backup_restore import restore_by_id, restore_flow
    from dbabrain.db.backup_catalog import BackupCatalogStore

    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()

    def said(job, chain):
        prep = restore_by_id.Prepared(
            restore_id=job.restore_id, job=job, engine="oracle", planner=None, secrets={}, host={}, point_in_time="",
            copy_only=False, dry_run=True, skip_transfer=False, data_dir=tmp_path, key=None, key_base64=None)
        return restore_flow.steps_said(restore_flow.dry_rows(prep, catalog=catalog, chain=chain))

    job = _load(tmp_path, _entry())
    steps = said(job, [{"op": "restore-full", "database": "",
                        "files": [{"name": "ORCL_FULL_2.dmp", "file_type": "EXP_DUMP"}]}])
    assert "4 Restore EXP_DUMP" in steps
    assert not any("RMAN" in step or "Check" in step for step in steps), steps
    [lands] = restore_by_id._where_it_lands(job, {}, host={}, data_dir=tmp_path, files=[])
    assert lands["lands"] == "schema(s) APPOWNER in FREEPDB1" and lands["will"].startswith("refused")
    # An RMAN entry keeps its duplicate: one step over the chain, then its check.
    rman = said(_load(tmp_path, _entry(oracle_restore_method="rman")),
                [{"op": "restore-full", "database": "ORCL", "files": [{"name": "L0_1.bkp", "file_type": "RMAN_L0"}]}])
    assert "4 Restore RMAN_L0" in rman and "5 Check" in rman


# --------------------------------------------------------------------------- #
# The first live drill, 2026-12-09: the lab PDB's temp file was broken
# --------------------------------------------------------------------------- #
def test_a_pdb_whose_temp_file_will_not_open_is_refused_before_anything_is_copied(target):
    target["temp"] = ("ORA-01187: cannot read from file  because it failed verification tests\n"
                      "ORA-01110: data file 203: '/opt/oracle/oradata/FREE/FREEPDB1/temp01.dbf'\n")
    with pytest.raises(RestoreStepError, match="cannot read its temp files.*ORA-01187.*temp01.dbf"):
        I.apply_import("full", dict(_REQUEST), [DUMP])
    assert not target["removed"] and not any("imp parfile" in c for c in target["commands"])


def test_a_failed_import_keeps_imp_s_log_and_says_every_error_code(target):
    target["log"] = LOG.replace("Import terminated successfully with warnings.",
                                "IMP-00019: row rejected due to ORACLE error 1187\n"
                                "IMP-00003: ORACLE error 1187 encountered\n"
                                "ORA-01187: cannot read from file  because it failed verification tests\n"
                                "Import terminated successfully with warnings.")
    with pytest.raises(RestoreStepError) as raised:
        I.apply_import("full", dict(_REQUEST), [DUMP])
    said = str(raised.value)
    assert "kept inside the target at /tmp/dbabrain_import.log" in said
    assert "IMP-00003 x1, IMP-00019 x1, IMP-00041 x1, ORA-01187 x1" in said
    assert not any(c.startswith("rm -f /tmp/dbabrain_import.log") for c in target["commands"])


def test_a_done_import_removes_imp_s_log(target):
    I.apply_import("full", dict(_REQUEST), [DUMP])
    assert any(c == "rm -f /tmp/dbabrain_import.log" for c in target["commands"])
    assert not any("dbabrain_import.log" in c and "imp parfile" in c and "rm -f" in c.split("imp parfile")[1]
                   and ".log" in c.split("imp parfile")[1].split("rm -f")[1] for c in target["commands"])


# --------------------------------------------------------------------------- #
# length_semantics CHAR: a pre-9i dump's columns made CHAR-length before its rows
# --------------------------------------------------------------------------- #
def _parfile_of(command: str) -> str:
    return I.base64.b64decode(command.split("printf %s ", 1)[1].split(" ", 1)[0].strip("'")).decode()


def test_a_byte_dump_into_a_multibyte_database_is_loaded_in_two_passes_and_nothing_is_deleted(target):
    target["widen"] = "HELD|APPOWNER|TRG_PAY\nWIDENED|4\n"
    answer = I.apply_import("full", {**_REQUEST, "length_semantics": "CHAR", "imp_params": ["indexes=n"]}, [DUMP])
    sent = [(c, _parfile_of(c)) for c in target["commands"] if "printf %s " in c]
    order = [("imp-structure" if "rows=n" in text else "imp-rows") if "imp parfile" in c
             else "widen" if "MODIFY" in text else "triggers-on" if "ENABLE;" in text else None for c, text in sent]
    assert [step for step in order if step] == ["imp-structure", "widen", "imp-rows", "triggers-on"]
    first, second = (text for c, text in sent if "imp parfile" in c)
    # The phase's parameters come last: imp keeps the last value of a key, so the entry cannot undo them.
    assert first.rstrip().endswith("rows=n\nconstraints=n\nindexes=n")
    assert second.rstrip().endswith("rows=y\nignore=y")
    widen = next(text for c, text in sent if "MODIFY" in text)
    assert "' CHAR))'" in widen and "char_used = 'B'" in widen and "JOIN dba_tables" in widen
    assert 'ALTER TRIGGER "APPOWNER"."TRG_PAY" ENABLE;' in next(text for c, text in sent if "ENABLE;" in text)
    everything = "\n".join(text for c, text in sent).upper()
    assert not any(word in everything for word in ("TRUNCATE", "DELETE ", "DROP "))
    assert (answer["char_length_columns"], answer["triggers_held_for_rows"]) == (4, 1)


def test_the_triggers_held_for_the_rows_are_turned_back_on_even_when_the_rows_fail(target, monkeypatch):
    target["widen"] = "HELD|APPOWNER|TRG_PAY\nWIDENED|4\n"
    real = I.run

    def run(host, command, timeout=0):
        if "imp parfile" in command and "ignore=y" in _parfile_of(command):
            target["commands"].append(command)
            raise RuntimeError("the connection dropped")
        return real(host, command, timeout)

    monkeypatch.setattr(I, "run", run)
    with pytest.raises(RuntimeError, match="connection dropped"):
        I.apply_import("full", {**_REQUEST, "length_semantics": "CHAR"}, [DUMP])
    assert any("ENABLE;" in _parfile_of(c) for c in target["commands"] if "printf %s " in c)
    assert target["removed"]       # the copy still goes


@pytest.mark.parametrize("missing", ["default_tablespace", "length_semantics"])
def test_an_import_request_states_its_tablespace_and_length_semantics(missing):
    """1.518: USERS and BYTE were the step's, not the entry's - a request that leaves one out is refused."""
    request = {"pdb": "FREEPDB1", "schemas": ["APPOWNER"], "nls_lang": "AMERICAN_AMERICA.WE8ISO8859P1",
               "default_tablespace": "USERS", "length_semantics": "BYTE"}
    del request[missing]
    with pytest.raises(RestoreStepError, match=missing):
        I.plan(request, [DUMP])


@pytest.mark.parametrize("limit", [None, 0, "7200", True])
def test_an_import_request_states_how_long_it_may_run(limit):
    """1.518: two hours were the step's; the entry's IMP_TIMEOUT_SECONDS is what the request carries."""
    request = {**_REQUEST, "timeout_seconds": limit}
    if limit is None:
        del request["timeout_seconds"]
    with pytest.raises(RestoreStepError, match="timeout_seconds states how long the import may run"):
        I.apply_import("full", request, [DUMP])


def test_an_imp_entry_states_the_three_and_upgrade_writes_what_the_step_had_decided():
    entry = {"restore_id": "ACME_ORA_IMP", "script": "s", "db_type": "oracle", "server_id": "A",
             "oracle_restore_method": "imp", "env": {"IMP_PDB": "FREEPDB1"}}
    names = {"env.IMP_DEFAULT_TABLESPACE", "env.IMP_LENGTH_SEMANTICS", "env.IMP_TIMEOUT_SECONDS"}
    assert names <= set(S.unstated(entry))
    assert not names & set(S.unstated({**entry, "oracle_restore_method": "rman"})), "RMAN imports nothing"
    S.state_record(entry)
    assert {k: entry["env"][k] for k in ("IMP_DEFAULT_TABLESPACE", "IMP_LENGTH_SEMANTICS", "IMP_TIMEOUT_SECONDS")} == {
        "IMP_DEFAULT_TABLESPACE": "USERS", "IMP_LENGTH_SEMANTICS": "BYTE", "IMP_TIMEOUT_SECONDS": "7200"}
    assert entry["env"]["IMP_PDB"] == "FREEPDB1", "what it stated is kept"


def test_length_semantics_is_byte_or_char_and_byte_is_one_pass(target):
    with pytest.raises(RestoreStepError, match="length_semantics is BYTE"):
        I.plan({**_REQUEST, "length_semantics": "UTF8"}, [DUMP])
    I.apply_import("full", dict(_REQUEST), [DUMP])
    assert len([c for c in target["commands"] if "imp parfile" in c]) == 1


def test_a_key_the_pass_sets_replaces_the_entry_s_own_never_twice():
    """The drill's third run: the entry's indexes=n beside the first pass's indexes=n, and imp refused the
    parameter file (IMP-00022) - it takes no key twice."""
    plan = _plan(imp_params=["grants=n", "indexes=n", "commit=y"], length_semantics="CHAR")
    for phase in (I.STRUCTURE_PARAMS, I.ROWS_PARAMS, ()):
        keys = [line.split("=", 1)[0].lower() for line in I.parfile(plan, phase).splitlines() if "=" in line]
        assert len(keys) == len(set(keys)), keys
    assert "commit=y" in I.parfile(plan, I.STRUCTURE_PARAMS) and "grants=n" in I.parfile(plan, I.ROWS_PARAMS)


def test_imp_s_last_word_behind_imp_00000_is_read_as_a_failure():
    log = I.read_log("IMP-00022: failed to process parameters, type 'IMP HELP=Y' for help\n"
                     "IMP-00000: Import terminated unsuccessfully\n")
    assert log.verdict == "failed" and log.errors == {"IMP-00022": 1, "IMP-00000": 1}


def test_an_empty_schema_left_by_a_stopped_run_is_taken_and_one_holding_objects_is_not(target):
    target["holds"] = "HOLDS|APPOWNER|0\n"
    I.apply_import("full", dict(_REQUEST), [DUMP])
    prepared = [_parfile_of(c) for c in target["commands"] if "printf %s " in c and "USER APPOWNER" in _parfile_of(c)]
    assert prepared and "ALTER USER APPOWNER" in prepared[0] and "CREATE USER" not in prepared[0]
    assert "DROP" not in prepared[0]


def test_the_schemas_are_compiled_before_their_invalid_objects_are_counted():
    """The 8i drill: 93 objects read INVALID straight after imp; compiled, 2 were - both broken in the source."""
    sql = I.count_sql({"APPOWNER.EMPLOYEE": 1, "APPOWNER.PAYROLL": 2})
    assert sql.count("UTL_RECOMP.RECOMP_SERIAL('APPOWNER')") == 1
    assert sql.index("RECOMP_SERIAL") < sql.index("'INVALID|'")
