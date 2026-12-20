"""An Oracle RMAN entry states whether its pieces are written compressed - and the script does as it says (2.2, 1.607).

rac01's first level 0 (2026-12-15) wrote 21 GB for a database whose datafiles hold far less: RMAN wrote plain backup
sets, skipping only the blocks never used, and the archived logs of the day went in as they were. The operator, the
same day: *fix it*. ``oracle_rman_compression`` is ``basic`` - ``AS COMPRESSED BACKUPSET`` with the BASIC algorithm,
set for the session, the one Oracle licenses with the database - or ``none``. Stated on every RMAN entry (an entry
that leaves it out is unstated, and ``upgrade-config`` writes ``none``, what every RMAN entry wrote before), handed to
each job as ``RMAN_COMPRESSION``, and the script refuses to run without it: a default in the script would decide a
backup's size where nobody reads it.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.backup_restore import backup as B
from dbabrain.common import backup as common_backup
from dbabrain.lib.restore import stated

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(common_backup.__file__).resolve().parents[1] / "backup_scripts" / "oracle"
BOTH = ["oracle_rman_database.sh", "oracle_rman_archivelog.sh"]
BASH = shutil.which("bash")


def _load(tmp_path, *, job_env=None, **fields):
    document = json.loads((REPO_ROOT / "data" / "restore_config.example.json").read_text(encoding="utf-8"))
    entry = next(e for e in document["backup_restore"]["backups"] if e["backup_id"] == "ACME_SALESDB_BASEBACKUP")
    entry.update({"db_type": "oracle", "record_chain": False, "oracle_sid": "LBR", **fields})
    if job_env is not None:
        entry["jobs"][0]["env"] = {**(entry["jobs"][0].get("env") or {}), **job_env}
    document["backup_restore"]["backups"] = [entry]
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return B.load_backup_jobs(path, strict=True)


# --------------------------------------------------------------------------- #
# The field
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("value", ["basic", "none"])
def test_the_stated_compression_reaches_every_job_as_rman_compression(tmp_path, value):
    jobs = _load(tmp_path, oracle_backup_method="rman", oracle_rman_compression=value)
    assert jobs and all(job.env["RMAN_COMPRESSION"] == value for job in jobs)


# A value outside the two the entry's own model refuses first since P4, naming the field and the value.
@pytest.mark.parametrize("fields, words", [
    ({"oracle_backup_method": "rman", "oracle_rman_compression": "high"},
     "it breaks backup_entry: oracle_rman_compression: Input should be 'basic' or 'none'; got 'high'"),
    ({"oracle_backup_method": "rman", "oracle_rman_compression": True},
     "it breaks backup_entry: oracle_rman_compression: Input should be 'basic' or 'none'; got True"),
    ({"oracle_backup_method": "exp", "oracle_rman_compression": "basic"}, "is an RMAN"),
])
def test_a_compression_that_cannot_apply_is_refused_when_the_entry_loads(tmp_path, fields, words):
    with pytest.raises(ValueError, match=words):
        _load(tmp_path, **fields)


def test_a_job_naming_another_compression_than_its_entry_is_refused(tmp_path):
    with pytest.raises(ValueError, match="is not the entry's oracle_rman_compression"):
        _load(tmp_path, oracle_backup_method="rman", oracle_rman_compression="basic",
              job_env={"RMAN_COMPRESSION": "none"})


def test_an_rman_entry_that_leaves_it_out_is_unstated_and_upgrade_config_writes_none():
    entry = {"backup_id": "ORA_DB", "db_type": "oracle", "server_id": "ORA-SRC", "backup_dir": "/b",
             "oracle_backup_method": "rman"}
    assert "oracle_rman_compression" in stated.unstated(entry, kind=stated.BACKUP_ENTRY)
    field = next(f for f in stated.BACKUP_ENTRY_FIELDS if f.name == "oracle_rman_compression")
    assert field.value_for(entry) == "none", "every RMAN entry before the field wrote plain backup sets"
    for other in ({**entry, "oracle_backup_method": "exp"}, {**entry, "db_type": "postgresql"}):
        assert "oracle_rman_compression" not in stated.unstated(other, kind=stated.BACKUP_ENTRY)


# --------------------------------------------------------------------------- #
# The scripts
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("script", BOTH)
def test_basic_writes_every_backup_set_compressed_with_the_basic_algorithm(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    assert "basic) as_backupset=\"AS COMPRESSED BACKUPSET \"" in text
    assert "compression_line=\"SET COMPRESSION ALGORITHM 'BASIC';\"" in text
    rman = text[text.index("${compression_line}"):]
    assert "BACKUP ${as_backupset}FILESPERSET 1 ARCHIVELOG ALL" in rman
    if script == "oracle_rman_database.sh":
        assert "BACKUP ${as_backupset}INCREMENTAL LEVEL ${level} DATABASE" in rman


def _compression_case(script: str) -> str:
    lines = (SCRIPTS / script).read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith('case "$rman_compression" in'))
    last = next(i for i, line in enumerate(lines) if i > first and line.strip() == "esac")
    return "\n".join(lines[first:last + 1])


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
@pytest.mark.parametrize("value, said", [
    ("", "DIE RMAN_COMPRESSION is not set"), ("high", "DIE RMAN_COMPRESSION must be basic or none"),
    ("basic", "AS COMPRESSED BACKUPSET |SET COMPRESSION ALGORITHM 'BASIC';"), ("none", "|")])
def test_the_script_runs_only_with_a_stated_compression(script, value, said):
    program = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        f"rman_compression='{value}'",
        _compression_case(script),
        'echo "${as_backupset}|${compression_line}"'])
    out = subprocess.run([BASH, "-s"], input=program.encode(), capture_output=True, timeout=30).stdout.decode()
    assert out.strip().startswith(said)
