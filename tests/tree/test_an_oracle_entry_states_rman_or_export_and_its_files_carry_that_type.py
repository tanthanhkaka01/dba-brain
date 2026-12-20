"""An Oracle backup entry says how it backs up - RMAN or an export - and its files carry that type.

The operator, 2026-12-07, after the first 8i exports were catalogued as ``FULL``: *the config must tell
an RMAN backup from an export, so dbabrain reads it and runs the right one - and the result file is
another type, not FULL, DIFF or LOG*. ``oracle_backup_method`` is ``rman``, ``exp`` (8i on, read by
imp) or ``expdp`` (Data Pump, read by impdp). It reaches every job's script as
``ORACLE_BACKUP_METHOD``, and each script refuses a method it does not carry out - an entry that says
exp is never backed up by RMAN because a job named the wrong script. An export's dump is ``EXP_DUMP``
or ``EXPDP_DUMP``: a whole backup (level full) that restores alone, retained under its own name.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import spec_builder
from dbabrain.common import backup as common_backup
from dbabrain.db import backup_catalog
from dbabrain.lib import cleanup_retention as R
from dbabrain.lib import integrity
from dbabrain.lib import offload as offload_rules
from dbabrain.lib.restore import stated

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(common_backup.__file__).resolve().parents[1] / "backup_scripts" / "oracle"


def _load(tmp_path, *, job_env=None, **fields):
    document = json.loads((REPO_ROOT / "data" / "restore_config.example.json").read_text(encoding="utf-8"))
    entry = next(e for e in document["backup_restore"]["backups"] if e["backup_id"] == "ACME_SALESDB_BASEBACKUP")
    entry.update(fields)
    if job_env is not None:
        entry["jobs"][0]["env"] = {**(entry["jobs"][0].get("env") or {}), **job_env}
    document["backup_restore"]["backups"] = [entry]
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return B.load_backup_jobs(path, strict=True)


def _oracle(tmp_path, method, **fields):
    return _load(tmp_path, db_type="oracle", record_chain=False, oracle_sid="LBR", oracle_backup_method=method,
                 **fields)


# --------------------------------------------------------------------------- #
# The field
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("method", ["rman", "exp", "expdp"])
def test_each_method_reaches_every_job_and_its_script_as_oracle_backup_method(tmp_path, method):
    jobs = _oracle(tmp_path, method)
    assert jobs and all(job.oracle_backup_method == method and job.env["ORACLE_BACKUP_METHOD"] == method
                        for job in jobs)


@pytest.mark.parametrize("fields, words", [
    # A value outside the enum is the entry's model's to refuse since P4, in its own words.
    ({"db_type": "oracle", "record_chain": False, "oracle_backup_method": "datapump"},
     "oracle_backup_method: Input should be 'rman', 'exp' or 'expdp'; got 'datapump'"),
    ({"db_type": "oracle", "record_chain": False, "oracle_backup_method": 1},
     "oracle_backup_method: Input should be 'rman', 'exp' or 'expdp'; got 1"),
    ({"oracle_backup_method": "rman"}, "oracle_backup_method is Oracle's"),
    ({"db_type": "oracle", "record_chain": True, "oracle_backup_method": "exp"}, "writes none"),
])
def test_a_method_that_cannot_apply_is_refused_when_the_entry_loads(tmp_path, fields, words):
    with pytest.raises(ValueError, match=words):
        _load(tmp_path, **fields)


def test_a_job_naming_another_method_than_its_entry_is_refused(tmp_path):
    with pytest.raises(ValueError, match="is not the entry's oracle_backup_method"):
        _oracle(tmp_path, "exp", job_env={"ORACLE_BACKUP_METHOD": "rman"})


def test_an_oracle_entry_that_leaves_it_out_is_unstated_and_upgrade_config_writes_rman():
    entry = {"backup_id": "ORA_DB", "db_type": "oracle", "server_id": "ORA-SRC", "backup_dir": "/b"}
    assert "oracle_backup_method" in stated.unstated(entry, kind=stated.BACKUP_ENTRY)
    field = next(f for f in stated.BACKUP_ENTRY_FIELDS if f.name == "oracle_backup_method")
    assert field.value_for(entry) == "rman", "every Oracle entry before the field ran RMAN"
    assert "oracle_backup_method" not in stated.unstated({**entry, "db_type": "postgresql"},
                                                         kind=stated.BACKUP_ENTRY)


# --------------------------------------------------------------------------- #
# The scripts refuse another method
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("script", ["oracle_rman_database.sh", "oracle_rman_archivelog.sh"])
def test_an_rman_script_runs_only_for_an_entry_whose_method_is_rman(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    assert '[ "${ORACLE_BACKUP_METHOD:-}" = "rman" ]' in text


def test_the_export_script_runs_only_for_an_entry_whose_method_is_exp():
    text = (SCRIPTS / "oracle_exp_windows.cmd").read_text(encoding="ascii")
    # Its receipt is a JSON line since 2.2 (1.620): the JScript helper writes the dump's type.
    assert 'if /i not "%ORACLE_BACKUP_METHOD%"=="exp" (' in text and "kv('type',jt('EXP_DUMP'))" in text


# --------------------------------------------------------------------------- #
# The files: their own type, level full
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind", ["EXP_DUMP", "EXPDP_DUMP"])
def test_an_export_dump_is_a_type_of_its_own_and_a_whole_backup(kind):
    assert kind in integrity.FILE_TYPES
    assert integrity.LEVEL_OF_FILE_TYPE[kind] == "full"


def test_each_method_writes_only_its_own_types():
    assert R.written_types("oracle", "exp") == ("EXP_DUMP",)
    assert R.written_types("oracle", "expdp") == ("EXPDP_DUMP",)
    assert "EXP_DUMP" not in R.written_types("oracle", "rman")
    assert R.written_types("oracle", "") == R.written_types("oracle", "rman")


def test_the_catalog_widens_every_file_type_check_to_the_export_dumps():
    widened = {(table, column) for table, column, _allowed in backup_catalog.WIDENED_CHECKS}
    for table in ("backup_files", "backup_file_checks", "copy_attempts", "restore_run_files"):
        assert (table, "file_type") in widened, table
    assert backup_catalog.CATALOG_SCHEMA_VERSION >= 13


# --------------------------------------------------------------------------- #
# Retention names the method's types
# --------------------------------------------------------------------------- #
def test_an_export_entry_keeps_its_dump_by_its_own_name_and_refuses_rmans(tmp_path):
    jobs = _oracle(tmp_path, "exp", cleanup_retention={"EXP_DUMP": 259200, "default": 259200})
    assert jobs[0].retention.window_for("EXP_DUMP") == 259200
    assert spec_builder._retention_per_type_env(jobs[0]) == {"RETENTION_EXP_DUMP_SECONDS": "259200"}
    with pytest.raises(R.CleanupRetentionError, match="RMAN_L0"):
        _oracle(tmp_path, "exp", cleanup_retention={"RMAN_L0": 259200, "default": 259200})


def test_an_rman_entry_never_names_an_export_dump(tmp_path):
    with pytest.raises(R.CleanupRetentionError, match="EXP_DUMP"):
        _oracle(tmp_path, "rman", cleanup_retention={"EXP_DUMP": 259200, "default": 259200})


def test_the_repository_keeps_an_export_dump_by_the_window_the_entry_names():
    retention = offload_rules.parse_repository_retention({"EXP_DUMP": 5184000}, db_type="oracle", method="exp")
    assert retention.window_for("EXP_DUMP") == 5184000
    with pytest.raises(offload_rules.OffloadConfigError):
        offload_rules.parse_repository_retention({"EXP_DUMP": 5184000}, db_type="oracle", method="rman")
