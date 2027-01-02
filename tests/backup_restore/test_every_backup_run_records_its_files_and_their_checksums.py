"""Every backup run records each file it wrote, with its checksum, and is verified (0.34.0, 1.212).

Why it matters: the operator, 2026-10-29 - *every backup run must be saved into the db: file name,
server, checksum - so every run is verified*. Until now a run left a ``job_runs`` row and one
``RESULT=ok`` line; which files it wrote, how big, with what hash, was nowhere. The scripts now
print one receipt line per file (a ``{"backup_file": ...}`` JSON line since 2.2, 1.620) - its sha256 taken where the file lies and the engine's own check
(VERIFYONLY WITH CHECKSUM, pg_verifybackup, RMAN VALIDATE) - and the run writes them to the catalog.

Two outcomes are new and are the point: a file the script could not hash, or whose engine check
failed, turns a "successful" run into an error; and a catalog that cannot be written does too. A
green run that is neither verified nor recorded is the failure this exists to end.
"""

from __future__ import annotations

import dataclasses
import json
import hashlib
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import no_repository, receipt_file, receipt_result, restore_run, step_row

from dbabrain.backup_restore import backup as backup_module

from dbabrain.backup_restore import workflow as workflow_module
from dbabrain.backup_restore.server_metadata import ServerMetadataPlan
from dbabrain.common import backup as common_backup
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.store import RunAlreadyClaimed
from dbabrain.lib import integrity as I
from dbabrain.lib.time_window import TimeWindow

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "dbabrain" / "common" / "backup_scripts"
SHA_A, SHA_B = "a" * 64, "b" * 64
# The bash found on PATH, by its full path: on Windows a bare "bash" starts WSL (System32 is searched
# first), which cannot see the test's folder.
BASH = shutil.which("bash")


def _line(db, file_type, path, sha=SHA_A, verify="passed", size=1024, note=None, **more):
    if note:
        more["note"] = note
    return receipt_file(db, file_type, path, sha=sha, verify=verify, size=size, **more)


# --------------------------------------------------------------------------- #
# The receipt line
# --------------------------------------------------------------------------- #
def test_a_receipt_line_is_read_into_the_catalogs_own_words():
    out = "\n".join([
        "-- APPDB full -> /b/APPDB/FULL/APPDB_FULL_20261029_010000Z.bak",
        _line("APPDB", "FULL", "/b/APPDB/FULL/APPDB_FULL_20261029_010000Z.bak"),
        _line("HR DB", "LOG", r"D:\SQL BK\HR DB\LOG\HR DB_LOG_1.trn", sha=SHA_B.upper()) + "\r",
        receipt_result(level="full", databases=["APPDB"], encrypted=False),
    ])
    files = I.parse_file_lines(out)

    assert [(f["database_name"], f["file_type"], f["file_name"]) for f in files] == [
        ("APPDB", "FULL", "APPDB_FULL_20261029_010000Z.bak"), ("HR DB", "LOG", "HR DB_LOG_1.trn")]
    assert files[0]["file_folder"] == "/b/APPDB/FULL" and files[0]["size_bytes"] == 1024
    assert files[1]["path"] == r"D:\SQL BK\HR DB\LOG\HR DB_LOG_1.trn", "a space in the path needs no quoting"
    assert files[1]["sha256"] == SHA_B, "upper-case hex is read as the same hash"


def test_a_file_the_script_could_not_hash_is_kept_as_unverified_not_dropped():
    files = I.parse_file_lines(_line("APPDB", "FULL", "/b/x.bak", sha="") + "\n"
                               + _line("APPDB", "FULL", "/b/y.bak", sha="not-a-hash"))
    assert [f["sha256"] for f in files] == [None, None]
    assert [I.file_verdict(f) for f in files] == ["hash_failed", "hash_failed"]
    assert I.file_verdict({"sha256": SHA_A, "size_bytes": 10, "engine_verify": "failed"}) == "verify_failed"
    assert I.file_verdict({"sha256": SHA_A, "size_bytes": 10, "engine_verify": "not_run"}) == "ok"


def test_a_file_whose_size_could_not_be_read_is_not_ok():
    """Every file records its size in bytes (the operator, 2026-10-29). A script whose ``stat`` failed
    prints a null ``size``: the file is kept, hashed, and called ``size_failed`` - never ``ok``."""
    files = I.parse_file_lines(_line("APPDB", "FULL", "/b/x.bak", size=None))
    assert files[0]["size_bytes"] is None and files[0]["sha256"] == SHA_A
    assert I.file_verdict(files[0]) == "size_failed"
    assert I.file_verdict({"sha256": SHA_A, "size_bytes": 0}) == "ok", "an empty file has a size: 0"


def test_backup_database_answers_the_files_its_script_printed(monkeypatch):
    out = _line("APPDB", "FULL", "/b/a.bak") + "\n" + receipt_result(level="full") + "\n"
    monkeypatch.setattr(common_backup, "run_script",
                        lambda host, script, **k: {"stdout": out, "stderr": "", "exit_code": 0})
    spec = common_backup.parse_backup_spec({"db_type": "sqlserver", "script": "echo", "level": "full",
                                            "timeout": 3600, "hash_timeout_seconds": 3600})

    result = common_backup.run_backup(spec)

    assert result["status"] == "done"
    assert [f["file_name"] for f in result["files"]] == ["a.bak"]


# --------------------------------------------------------------------------- #
# Into the catalog
# --------------------------------------------------------------------------- #
@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _job(backup_id="ACME_250_APPDB", db_type="sqlserver", job="full", level="full"):
    """A job as the loader gives it: its level stated (2.5.0, Q10) and its entry with no repository."""
    return backup_module.BackupJob(
        backup_id=backup_id, job=job, level=level, db_type=db_type, server_id="ACME-192-0-2-250",
        script="x.sh", backup_dir="/b", cleanup_retention=691200, time_window=TimeWindow(timeout=3600),
        server_metadata=ServerMetadataPlan(), offload=no_repository())


def _result(job, lines, status="done"):
    out = "\n".join(lines)
    return backup_module.BackupRunResult(job=job, status=status, exit_code=0, duration_ms=5,
                                         stdout=out, stderr="", files=I.parse_file_lines(out))


def test_a_run_and_its_files_are_written_whole_and_a_log_finds_its_full(catalog):
    full_job, log_job = _job(job="full"), _job(job="log", level="log")
    first = backup_module.record_in_catalog(
        catalog, full_job, _result(full_job, [_line("APPDB_PROD", "FULL", "/b/APPDB_PROD/FULL/f.bak")]),
        job_run_id=10, started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:10:00Z")
    second = backup_module.record_in_catalog(
        catalog, log_job, _result(log_job, [_line("APPDB_PROD", "LOG", "/b/APPDB_PROD/LOG/l.trn", sha=SHA_B)]),
        job_run_id=11, started_at="2026-10-29T01:15:00Z", finished_at="2026-10-29T01:15:05Z")

    assert first["level"] == "full" and second["level"] == "log"
    assert first["verified"] == 1 and first["unverified"] == []
    rows = catalog.backup_history(server_id="ACME-192-0-2-250")
    assert [(r["file_type"], r["file_name"], r["checksum_after_backup"], r["verdict"]) for r in rows] == [
        ("FULL", "f.bak", SHA_A, "ok"), ("LOG", "l.trn", SHA_B, "ok")]
    assert rows[1]["chain_parent_file_id"] == rows[0]["file_id"], "the log names the full it needs"
    assert rows[0]["job_run_id"] == 10 and rows[0]["backup_id"] == "ACME_250_APPDB"
    with catalog.connect() as conn:
        runs = [dict(r) for r in conn.execute("SELECT * FROM backup_runs ORDER BY backup_run_id")]
    assert [(r["status"], r["level"], r["files_count"], r["engine_verify"]) for r in runs] == [
        ("DONE", "full", 1, "passed"), ("DONE", "log", 1, "passed")]


def test_a_run_that_wrote_nothing_is_recorded_at_its_jobs_level(catalog):
    """Its level is its job's (2.5.0, Q10): a failed run with no file is still a FULL a later run's recover step reads
    - and a job loaded before it stated one has none to give."""
    job = _job()
    summary = backup_module.record_in_catalog(catalog, job, _result(job, ["no database to back up"]),
                                              job_run_id=1, started_at="2026-10-29T01:00:00Z",
                                              finished_at="2026-10-29T01:00:01Z")
    assert summary["files"] == 0 and summary["level"] == "full"
    unstated = dataclasses.replace(job, level="")
    summary = backup_module.record_in_catalog(catalog, unstated, _result(unstated, ["no database to back up"]),
                                              job_run_id=2, started_at="2026-10-29T02:00:00Z",
                                              finished_at="2026-10-29T02:00:01Z")
    assert summary["files"] == 0 and summary["level"] is None


def test_an_unhashed_or_unverified_file_makes_the_catalogued_run_an_error(catalog):
    job = _job()
    summary = backup_module.record_in_catalog(
        catalog, job, _result(job, [_line("A", "FULL", "/b/a.bak", sha=""),
                                    _line("B", "FULL", "/b/b.bak", verify="failed")]),
        job_run_id=1, started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:10:00Z")
    assert summary["unverified"] == ["a.bak (hash_failed)", "b.bak (verify_failed)"]
    with catalog.connect() as conn:
        run = dict(conn.execute("SELECT * FROM backup_runs").fetchone())
    assert run["status"] == "ERROR" and run["engine_verify"] == "failed"


# --------------------------------------------------------------------------- #
# The scheduled run
# --------------------------------------------------------------------------- #
class _Store:
    """job_runs as the scheduler sees it, keeping what the last update said."""

    rows: list[dict] = []

    @classmethod
    def from_config(cls, config, **kwargs):
        return cls()

    def fetch_latest_job_runs_by_job_code(self):
        return {}

    def fetch_running_job_runs(self, _prefix=""):
        return []

    def job_run_started_since(self, job_code, since):
        return False

    def insert_job_run(self, run):
        if any(r["status"] == "RUNNING" and r["claim_key"] == run.claim_key for r in _Store.rows):
            raise RunAlreadyClaimed(run.claim_key)
        _Store.rows.append({"claim_key": run.claim_key, "status": "RUNNING"})
        return len(_Store.rows)

    def update_job_run(self, *, log_id, status, message, error_text=None, metadata=None, **kwargs):
        _Store.rows[log_id - 1].update(status=status, message=message, error_text=error_text,
                                       metadata=metadata, level=kwargs.get("level"))


def _scheduled(monkeypatch, catalog, job, lines, *, seen_env=None, runtime_dir=None):
    _Store.rows = []
    monkeypatch.setattr(backup_module, "DbaBrainStore", _Store)
    monkeypatch.setattr(backup_module, "BackupCatalogStore",
                        SimpleNamespace(from_config=lambda config: catalog))
    _emit = lambda **k: None
    monkeypatch.setattr(backup_module, "emit_backup_restore_event", _emit)
    monkeypatch.setattr(workflow_module, "emit_backup_restore_event", _emit)
    monkeypatch.setattr(backup_module.schedule, "reap_stale_runs", lambda **k: [])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: None)
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "export_for_backup", lambda *a, **k: {"ok": True})

    def execute(item, **kwargs):
        if seen_env is not None:
            seen_env.update(kwargs.get("env_overrides") or {})
        return _result(item, lines + [receipt_result()])

    monkeypatch.setattr(backup_module, "execute_backup_job", execute)
    workflow_module.run_backup(app_config=SimpleNamespace(runtime_dir=runtime_dir), config_path="x", force=True)
    return _Store.rows[0]


def test_a_verified_run_says_so_in_its_message(monkeypatch, catalog):
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak"),
                                                    _line("B", "FULL", "/b/b.bak", sha=SHA_B)])
    assert row["status"] == "DONE"
    assert "2/2 file(s) hashed and verified" in row["message"]
    assert row["metadata"]["catalog"]["files"] == 2


def test_a_run_with_an_unverified_file_ends_as_an_error_that_names_it(monkeypatch, catalog):
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak", sha="")])
    assert row["status"] == "ERROR"
    assert "written but not verified: a.bak (hash_failed)" in row["error_text"]
    assert "not verified" in row["message"]


def test_a_catalog_that_cannot_be_written_ends_the_run_as_an_error(monkeypatch, catalog, tmp_path):
    """And its whole receipt is kept on the node (2.5.0, 2.2.0.5 S6): nothing else names the files it wrote."""
    def refuse(**_kwargs):
        raise OSError("the store is unreachable")

    monkeypatch.setattr(catalog, "record_backup", refuse)
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak")], runtime_dir=tmp_path)
    assert row["status"] == "ERROR"
    assert "the backup catalog could not be written: OSError: the store is unreachable" in row["error_text"]
    [kept] = (tmp_path / "receipts").glob("*.json")
    assert str(kept) in row["error_text"]
    assert [file["path"] for file in json.loads(kept.read_text(encoding="utf-8"))["files"]] == ["/b/a.bak"]


def test_a_postgresql_job_is_told_where_the_wal_catalog_left_off(monkeypatch, catalog):
    job = _job(backup_id="STORE_WAL", db_type="postgresql", job="wal", level="log")
    # The earlier run catalogued an hour before: two runs of one entry are never one moment (its catalog row is
    # keyed on the entry and its start).
    backup_module.record_in_catalog(catalog, job, _result(job, [
        _line("cluster", "WAL", "/b/wal/000000010000000000000007", verify="not_run"),
        _line("cluster", "WAL", "/b/wal/000000010000000000000008", verify="not_run", sha=SHA_B),
        receipt_result()]), job_run_id=900, started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:00:05Z")
    seen: dict = {}
    _scheduled(monkeypatch, catalog, job, [], seen_env=seen)
    assert seen["CATALOG_AFTER"] == "000000010000000000000008"


def test_a_wal_job_whose_catalog_holds_no_segment_yet_is_given_none_rather_than_an_empty_one(
        monkeypatch, catalog):
    """The first run after the catalog exists. Sent empty, the spec refused it - an empty env value is
    how a missing secret arrives - and the store's own WAL job failed its first run on the worker
    (2.87.51, 2026-10-29). Absent, the script starts from the first segment."""
    seen: dict = {}
    _scheduled(monkeypatch, catalog, _job(backup_id="STORE_WAL", db_type="postgresql", job="wal", level="log"), [],
               seen_env=seen)
    assert "CATALOG_AFTER" not in seen


def test_a_sql_server_job_is_given_no_wal_position(monkeypatch, catalog):
    seen: dict = {}
    _scheduled(monkeypatch, catalog, _job(), [], seen_env=seen)
    assert "CATALOG_AFTER" not in seen


# --------------------------------------------------------------------------- #
# The scripts print the receipt
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("script", [
    "sqlserver/mssql_backup_database.sh", "sqlserver/mssql_backup_database.ps1",
    "postgresql/pg_basebackup_database.sh", "postgresql/pg_archive_wal.sh",
    "oracle/oracle_rman_database.sh", "oracle/oracle_rman_archivelog.sh",
])
def test_every_backup_script_prints_the_one_receipt_line(script):
    """A ``{"backup_file": ...}`` JSON line with every key of ``output_receipt_backup_file`` (2.2, 1.620),
    and a ``{"result": ...}`` line - the ``FILE<TAB>`` and ``RESULT=`` text is gone."""
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    assert '{"backup_file":{"db":' in text, script
    for key in ("type", "size", "sha256", "verify", "encrypted", "host_path", "container", "path"):
        assert f'"{key}":' in text, f"{script}: no {key}"
    assert '{"result":{"status":' in text, script
    assert "FILE\t" not in text and "FILE`t" not in text and "RESULT=" not in text, script


def test_sql_server_verifyonly_checks_the_page_checksums_too():
    for script in ("sqlserver/mssql_backup_database.sh", "sqlserver/mssql_backup_database.ps1"):
        text = (SCRIPTS / script).read_text(encoding="utf-8")
        assert "RESTORE VERIFYONLY" in text and "WITH CHECKSUM;" in text, script


def _json_helpers(script):
    """The script's own json_text / json_int / json_bool (2.2, 1.620): a block cut out of it prints its
    receipt through them."""
    lines = (SCRIPTS / script).read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("json_text() {"))
    last = next(i for i, line in enumerate(lines) if i > first and line.startswith("die() {"))
    return "\n".join(lines[first:last])


def _bash_block(script, start, end):
    lines = (SCRIPTS / script).read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith(start))
    last = next(i for i, line in enumerate(lines) if i > first and line.startswith(end))
    return "\n".join(lines[first:last])


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_the_wal_receipt_lists_only_full_segments_after_the_catalogs_last(tmp_path):
    wal = tmp_path / "wal"
    wal.mkdir()
    for name, body in (("000000010000000000000001", b"one"), ("000000010000000000000002", b"two"),
                       ("000000010000000000000003", b"three"), ("00000002.history", b"h"),
                       ("000000010000000000000004.partial", b"p")):
        (wal / name).write_bytes(body)
    block = _bash_block("postgresql/pg_archive_wal.sh", "# The file's path on this server, not inside the container (0.34.0)", "# --- 3.")
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }', _json_helpers("postgresql/pg_archive_wal.sh"),
        f"wal_dir='{wal.as_posix()}'", "container=''",
        "CATALOG_AFTER=000000010000000000000001", "CATALOG_MAX_FILES=200", block])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()
    files = I.parse_file_lines(out)

    assert [f["file_name"] for f in files] == ["000000010000000000000002", "000000010000000000000003"]
    assert files[0]["sha256"] == hashlib.sha256(b"two").hexdigest()
    assert {f["file_type"] for f in files} == {"WAL"}


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_segment_names_are_compared_as_text_never_as_numbers(tmp_path):
    """The worker's case (2026-10-29, 10:52Z): the catalog's newest segment was all digits, so awk
    compared numerically - an older ``...81000000E3`` read as 1e17 and was listed again (a duplicate
    key, every WAL run failing), while the new ``...8400000068`` equalled ``...67`` in double
    precision and was missed."""
    wal = tmp_path / "wal"
    wal.mkdir()
    for name in ("0000000100000081000000E3", "000000010000008400000067", "000000010000008400000068",
                 "0000000100000084000000A0"):
        (wal / name).write_bytes(name.encode())
    block = _bash_block("postgresql/pg_archive_wal.sh", "# The file's path on this server, not inside the container (0.34.0)", "# --- 3.")
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }', _json_helpers("postgresql/pg_archive_wal.sh"),
        f"wal_dir='{wal.as_posix()}'", "container=''",
        "CATALOG_AFTER=000000010000008400000067", "CATALOG_MAX_FILES=200", block])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()

    assert [f["file_name"] for f in I.parse_file_lines(out)] == [
        "000000010000008400000068", "0000000100000084000000A0"]


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_rman_pieces_are_typed_by_their_tag_hashed_and_validated(tmp_path):
    (tmp_path / "ORCL_L0_a.bkp").write_bytes(b"level 0")
    (tmp_path / "arch_ORCL_b.bkp").write_bytes(b"archivelog")
    block = _bash_block("oracle/oracle_rman_database.sh", "# The file's path on this server, not inside the container (0.34.0)", "RMAN_IN=")
    rman_out = (f"piece handle={tmp_path.as_posix()}/ORCL_L0_a.bkp tag=DBOPS_L0 comment=NONE\n"
                f"piece handle={tmp_path.as_posix()}/arch_ORCL_b.bkp tag=DBOPS_ARCH comment=NONE")
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }', _json_helpers("oracle/oracle_rman_database.sh"),
        # A fake database: two sets hold this run's two pieces, the validation is clean.
        "run_rman() { input=$(cat); case \"$input\" in "
        f"*\"'SET|'\"*) printf 'SET|{tmp_path.as_posix()}/ORCL_L0_a.bkp|12\\nSET|{tmp_path.as_posix()}/arch_ORCL_b.bkp|13\\n';; "
        "VALIDATE*) printf 'Finished validate\\n';; esac; }",
        "run_started=$(date +%s); sid_export=''; oracle_sid=ORCL; container=''", block,
        f"emit_pieces '{rman_out}'"])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()
    files = {f["file_name"]: f for f in I.parse_file_lines(out)}

    assert files["ORCL_L0_a.bkp"]["file_type"] == "RMAN_L0"
    assert files["arch_ORCL_b.bkp"]["file_type"] == "ARCHIVELOG"
    assert files["ORCL_L0_a.bkp"]["sha256"] == hashlib.sha256(b"level 0").hexdigest()
    assert files["ORCL_L0_a.bkp"]["engine_verify"] == "passed"
    assert "VALIDATE BACKUPSET 12,13" in files["ORCL_L0_a.bkp"]["engine_verify_text"]


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", ["oracle/oracle_rman_database.sh", "oracle/oracle_rman_archivelog.sh"])
def test_a_piece_rman_only_crosschecked_or_deleted_is_not_this_runs(tmp_path, script):
    # A lab drill, 2026-11-16: CROSSCHECK BACKUP printed the first level 0's pieces as
    # `backup piece handle=... RECID=...`, the second level 0 catalogued them as its own, and the
    # catalog refused the whole run on a duplicate path.
    for name, body in (("ORCL_L0_new.bkp", b"new"), ("arch_ORCL_old.bkp", b"old")):
        (tmp_path / name).write_bytes(body)
    block = _bash_block(script, "# The file's path on this server, not inside the container (0.34.0)", "RMAN_IN=")
    rman_out = (f"piece handle={tmp_path.as_posix()}/ORCL_L0_new.bkp tag=DBOPS_L0 comment=NONE\n"
                "crosschecked backup piece: found to be 'AVAILABLE'\n"
                f"backup piece handle={tmp_path.as_posix()}/arch_ORCL_old.bkp RECID=5 STAMP=1217000000\n"
                "deleted backup piece\n"
                f"backup piece handle={tmp_path.as_posix()}/arch_ORCL_gone.bkp RECID=2 STAMP=1216000000")
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }', _json_helpers(script),
        "run_rman() { input=$(cat); case \"$input\" in "
        f"*\"'SET|'\"*) printf 'SET|{tmp_path.as_posix()}/ORCL_L0_new.bkp|14\\n';; "
        "VALIDATE*) printf 'Finished validate\\n';; esac; }",
        "run_started=$(date +%s); sid_export=''; oracle_sid=ORCL; container=''; enc_line=''", block,
        f"emit_pieces '{rman_out}'"])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()

    assert [f["file_name"] for f in I.parse_file_lines(out)] == ["ORCL_L0_new.bkp"]


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", ["oracle/oracle_rman_database.sh", "oracle/oracle_rman_archivelog.sh"])
@pytest.mark.parametrize("unusable, verdict", [("77", "passed"), ("12", "failed")])
def test_a_run_is_judged_by_its_own_sets_and_not_by_one_another_job_wrote_meanwhile(tmp_path, script, unusable, verdict):
    """A lab drill, 2026-12-26: a piece written beside a level 0 was gone from the disk - copied away and removed, as an offload does -
    when the level 0 validated every set completed in its time. All its own pieces were good, and the run ended as unusable."""
    (tmp_path / "ORCL_L0_a.bkp").write_bytes(b"level 0")
    mine, other = f"{tmp_path.as_posix()}/ORCL_L0_a.bkp", f"{tmp_path.as_posix()}/arch_ORCL_gone.bkp"
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }', _json_helpers(script),
        "run_rman() { input=$(cat); case \"$input\" in "
        f"*\"'SET|'\"*) printf 'SET|{mine}|12\\nSET|{other}|77\\n';; "
        f"VALIDATE*[\\ ,]{unusable}[\\;,]*) printf 'RMAN-00569: error stack\\nORA-19505: failed to identify file\\n';; "
        "VALIDATE*) printf 'Finished validate\\n';; esac; }",
        "run_started=$(date +%s); sid_export=''; oracle_sid=ORCL; container=''; enc_line=''",
        _bash_block(script, "# The file's path on this server, not inside the container (0.34.0)", "RMAN_IN="),
        f"emit_pieces 'piece handle={mine} tag=DBOPS_L0 comment=NONE'"])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()

    [piece] = I.parse_file_lines(out)
    assert piece["engine_verify"] == verdict and "VALIDATE BACKUPSET 12" in piece["engine_verify_text"] and "77" not in piece["engine_verify_text"]
    assert ("DIE RMAN VALIDATE found a backup set of this run unusable." in out) is (verdict == "failed")


# --------------------------------------------------------------------------- #
# Where the file is on the server, and whether it still is (the operator, 2026-10-29)
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_a_file_in_a_container_is_given_its_path_on_the_server_through_the_mount():
    block = _bash_block("sqlserver/mssql_backup_database.sh",
                        "# The file's path on this server, not inside the container (0.34.0)", "}")
    harness = "\n".join([
        # Two mounts, one inside the other: the longest that holds the file is the one it is in.
        "fake_docker() { printf '/var/opt/mssql|/srv/mssql\\n/var/opt/mssql/backup|/opt/db_backups/mssql\\n'; }",
        "DOCKER=fake_docker; container=mssql", block + "\n}",
        'echo "[$(host_path_of /var/opt/mssql/backup/APPDB/FULL/a.bak)]"',
        'echo "[$(host_path_of /var/opt/mssql/data/x.mdf)]"',
        'echo "[$(host_path_of /tmp/orphan.bak)]"',
        "container=''", 'echo "[$(host_path_of /opt/b/a.bak)]"'])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode().split()
    assert out == ["[/opt/db_backups/mssql/APPDB/FULL/a.bak]", "[/srv/mssql/data/x.mdf]", "[]",
                   "[/opt/b/a.bak]"], "no mount holds the third: it lives in the container alone"


def test_the_receipt_carries_the_host_path_and_the_container():
    line = _line("APPDB", "FULL", "/var/opt/mssql/backup/APPDB/FULL/a.bak", size=1,
                 host_path="/opt/db_backups/mssql/APPDB/FULL/a.bak", container="mssql")
    item = I.parse_file_lines(line)[0]
    assert item["host_path"] == "/opt/db_backups/mssql/APPDB/FULL/a.bak"
    assert item["container_name"] == "mssql"
    plain = I.parse_file_lines(_line("APPDB", "FULL", r"D:\SQLBK\a.bak"))[0]
    assert plain["host_path"] == r"D:\SQLBK\a.bak", "without a container the engine's path is the server's"


def test_a_written_file_is_on_disk_and_matches_its_stored_checksum(catalog):
    job = _job()
    line = _line("APPDB", "FULL", "/var/opt/mssql/backup/a.bak", size=1, host_path="/opt/bk/a.bak", container="mssql")
    backup_module.record_in_catalog(catalog, job, _result(job, [line]), job_run_id=1,
                                    started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:10:00Z")
    row = catalog.backup_history(server_id="ACME-192-0-2-250")[0]
    assert (row["host_path"], row["container_name"]) == ("/opt/bk/a.bak", "mssql")
    assert (row["on_disk"], row["checksum_matches"]) == (1, 1)


def test_a_later_check_is_held_to_the_checksum_the_catalog_stored(catalog):
    file_id = catalog.record_backup_file(
        server_id="S", engine="sqlserver", file_name="a.bak", file_type="FULL", file_path="/b/a.bak",
        checksum_after_backup=SHA_A, size_bytes=1024, verdict="ok")

    assert catalog.check_backup_file(file_id, checksum_now=SHA_A) == "match"
    assert catalog.check_backup_file(file_id, checksum_now=SHA_B) == "mismatch"
    row = catalog.backup_history(server_id="S")[0]
    assert (row["on_disk"], row["checksum_matches"], row["state"]) == (1, 0, "mismatch")
    assert row["checksum_after_backup"] == SHA_A, "what the backup wrote is never rewritten"

    assert catalog.check_backup_file(file_id, checksum_now=None) == "missing"
    row = catalog.backup_history(server_id="S")[0]
    assert (row["on_disk"], row["checksum_matches"], row["state"]) == (0, None, "missing")

    assert catalog.check_backup_file(file_id, checksum_now=SHA_A) == "match"
    row = catalog.backup_history(server_id="S")[0]
    assert (row["on_disk"], row["checksum_matches"], row["state"]) == (1, 1, "present")


def test_a_copied_file_is_held_to_the_stored_checksum_on_both_sides(catalog):
    run = catalog.start_restore_run(action="copy_only", source_server_id="S", target_server_id="T",
                                    copy_max_retry=3)
    run_file = catalog.add_run_file(
        restore_run_id=run, source_server_id="S", target_server_id="T", file_name="a.trn",
        file_type="LOG", source_path="/s/a.trn", target_path="/t/a.trn", copy_max_retry=3,
        source_host_path="/srv/s/a.trn", target_host_path="/srv/t/a.trn",
        checksum_after_backup=SHA_A, checksum_source_before_copy=SHA_A, verdict="copying")

    assert catalog.check_run_file(run_file, side="source", checksum_now=SHA_A) == "match"
    assert catalog.check_run_file(run_file, side="target", checksum_now=SHA_B) == "mismatch"
    row = catalog.run_files(run)[0]
    assert (row["source_on_disk"], row["source_checksum_matches"]) == (1, 1)
    assert (row["target_on_disk"], row["target_checksum_matches"]) == (1, 0)
    assert (row["source_host_path"], row["target_host_path"]) == ("/srv/s/a.trn", "/srv/t/a.trn")

    assert catalog.check_run_file(run_file, side="target", checksum_now=None) == "missing"
    row = catalog.run_files(run)[0]
    assert (row["target_on_disk"], row["target_checksum_matches"]) == (0, None)


def test_the_copy_gate_fills_both_sides_as_it_copies(catalog):
    from dbabrain.backup_restore.copy_gate import FileToCopy, copy_verified

    run = catalog.start_restore_run(action="copy_only", source_server_id="S", target_server_id="T",
                                    copy_max_retry=3)
    good = hashlib.sha256(b"bytes").hexdigest()
    target: dict = {}

    def copy(_item):
        target["sha"] = good
        return 5

    copy_verified(
        FileToCopy(source_server_id="S", target_server_id="T", file_name="a.trn", file_type="LOG",
                   source_path="/s/a.trn", target_path="/t/a.trn", checksum_after_backup=good,
                   source_host_path="/srv/s/a.trn", target_host_path="/srv/t/a.trn"),
        integrity=I.RestoreIntegrity(), hash_source=lambda p: (good, 5),
        hash_target=lambda p: (target["sha"], 5) if target else None, copy=copy,
        catalog=catalog, restore_run_id=run, sleep=lambda s: None)
    row = catalog.run_files(run)[0]
    assert (row["source_on_disk"], row["source_checksum_matches"]) == (1, 1)
    assert (row["target_on_disk"], row["target_checksum_matches"]) == (1, 1)
    assert row["source_host_path"] == "/srv/s/a.trn" and row["target_host_path"] == "/srv/t/a.trn"
    assert row["source_checked_at"] and row["target_checked_at"]
    attempt = catalog.attempts(row["run_file_id"])[0]
    assert (attempt["source_host_path"], attempt["target_host_path"]) == ("/srv/s/a.trn", "/srv/t/a.trn")


def _receipt(db, file_type, sha, host_path, path):
    return _line(db, file_type, path, sha=sha, size=1, host_path=host_path, container="m")


def test_verify_backup_files_rehashes_on_the_server_and_names_what_changed(monkeypatch, catalog):
    job = _job()
    lines = [_receipt("A", "FULL", SHA_A, "/srv/a.bak", "/c/a.bak"),
             _receipt("B", "FULL", SHA_B, "/srv/b.bak", "/c/b.bak"),
             _receipt("C", "FULL", SHA_A, "/srv/c.bak", "/c/c.bak"),
             _receipt("cluster", "FULL_BASE", SHA_B, "/srv/base/20261101T010000Z_FULL", "/c/base/20261101T010000Z_FULL"),
             _receipt("D", "FULL", SHA_A, "", "/c/d.bak")]
    backup_module.record_in_catalog(catalog, job, _result(job, lines), job_run_id=1,
                                    started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:10:00Z")
    asked: dict = {}

    def file_checksum(command, request, **_kw):
        asked.update(request)
        # a.bak intact; b.bak changed; c.bak gone; the base backup's manifest intact.
        return {"files": [{"path": "/srv/a.bak", "sha256": SHA_A, "size_bytes": 1},
                          {"path": "/srv/b.bak", "sha256": "c" * 64, "size_bytes": 1},
                          {"path": "/srv/base/20261101T010000Z_FULL/backup_manifest", "sha256": SHA_B, "size_bytes": 1}],
                "missing": ["/srv/c.bak"]}

    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", file_checksum)
    # The day after the run: c.bak is inside its 8-day window, so its going is "gone", not retention.
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: "2026-10-30T00:00:00Z")

    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    assert "/srv/base/20261101T010000Z_FULL/backup_manifest" in asked["paths"], "a base backup is held by its manifest"
    assert asked["host"]["host"] == "192.0.2.10" and asked["host"]["runtime"] == "linux"
    assert summary["checked"] == 4 and summary["match"] == 2
    assert [m["file"] for m in summary["mismatch"]] == ["b.bak"]
    assert [m["file"] for m in summary["missing"]] == ["c.bak"]
    assert summary["skipped"] == [{"file": "d.bak", "why": "in no mount of its container - no path on the server"}]
    rows = {r["file_name"]: r for r in catalog.backup_history(server_id="ACME-192-0-2-250")}
    assert (rows["b.bak"]["on_disk"], rows["b.bak"]["checksum_matches"]) == (1, 0)
    assert (rows["c.bak"]["on_disk"], rows["c.bak"]["checksum_matches"]) == (0, None)


def test_every_file_says_whether_its_script_wrote_it_encrypted(catalog):
    """The operator, 2026-10-30: the page shows whether each backup file is encrypted. The answer is
    the script's own - it wrote the file WITH ENCRYPTION (SQL Server) or SET ENCRYPTION ON (RMAN)
    exactly when a passphrase was given - and a line that says null stays unknown, never "no"."""
    job = _job()
    lines = [_line("APPDB", "FULL", "/b/a.bak", encrypted=True), _line("APPDB", "FULL", "/b/b.bak", encrypted=False),
             _line("APPDB", "FULL", "/b/c.bak", encrypted=None)]
    assert [item["encrypted"] for item in I.parse_file_lines("\n".join(lines))] == [True, False, None]
    backup_module.record_in_catalog(catalog, job, _result(job, lines), job_run_id=1,
                                    started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:10:00Z")
    rows = {r["file_name"]: r["encrypted"] for r in catalog.backup_history(server_id="ACME-192-0-2-250")}
    assert rows == {"a.bak": 1, "b.bak": 0, "c.bak": None}


@pytest.mark.parametrize("script, says", [
    ("sqlserver/mssql_backup_database.sh", 'encrypt_clause" ] && f_encrypted=yes'),
    ("sqlserver/mssql_backup_database.ps1", "$fileEncrypted = if ($encPassword)"),
    ("oracle/oracle_rman_database.sh", 'enc_line" ] && p_encrypted=yes'),
    ("oracle/oracle_rman_archivelog.sh", 'enc_line" ] && p_encrypted=yes'),
    ("postgresql/pg_basebackup_database.sh", '"encrypted":false'),
    ("postgresql/pg_archive_wal.sh", '"encrypted":false'),
])
def test_every_backup_script_states_encrypted_on_each_file_line(script, says):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    assert says in text
    assert '"encrypted":' in text[text.index('{"backup_file":'):], script


# --------------------------------------------------------------------------- #
# Each file's own start (0.35.0, 1.254)
# --------------------------------------------------------------------------- #
def test_a_file_carries_the_moment_its_own_backup_began():
    """The run's start is the first database's; a run of twenty databases put hours between the two."""
    line = _line("APPDB", "FULL", "/b/x.bak", start="2026-11-02T01:15:00Z")
    assert I.parse_file_lines(line)[0]["backup_started_at"] == "2026-11-02T01:15:00Z"


@pytest.mark.parametrize("start", ["", "2026-11-02 01:15", "yesterday", "2026-11-02T01:15:00+07:00"])
def test_a_start_that_is_not_a_utc_stamp_is_unknown_never_a_guess(start):
    line = _line("APPDB", "FULL", "/b/x.bak", start=start)
    assert I.parse_file_lines(line)[0]["backup_started_at"] is None


def test_the_catalog_keeps_each_files_start_and_not_the_runs(catalog):
    job = _job()
    lines = [_line(db, "FULL", f"/b/{db}/f.bak", start=start)
             for db, start in (("APPDB", "2026-11-02T01:00:05Z"), ("HRDB", "2026-11-02T03:40:00Z"))]
    lines.append(_line("OLDDB", "FULL", "/b/OLDDB/f.bak"))      # a script that knows no start says ""
    backup_module.record_in_catalog(catalog, job, _result(job, lines), job_run_id=1,
                                    started_at="2026-11-02T01:00:00Z", finished_at="2026-11-02T04:00:00Z")
    rows = {r["database_name"]: r for r in catalog.backup_history(server_id="ACME-192-0-2-250")}
    assert rows["APPDB"]["backup_started_at"] == "2026-11-02T01:00:05Z"
    assert rows["HRDB"]["backup_started_at"] == "2026-11-02T03:40:00Z"
    assert rows["OLDDB"]["backup_started_at"] is None, "unknown, not the run's start"


@pytest.mark.parametrize("script", [
    "sqlserver/mssql_backup_database.sh", "sqlserver/mssql_backup_database.ps1",
    "postgresql/pg_basebackup_database.sh", "oracle/oracle_rman_database.sh", "oracle/oracle_rman_archivelog.sh",
])
def test_every_script_that_starts_a_backup_says_when(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    receipt = text[text.index('{"backup_file":'):]
    assert '"start":' in receipt[:receipt.index('"path":')], script


# --------------------------------------------------------------------------- #
# The rolling scrub (0.35.0, 1.218)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("entry, expected", [({}, 20), ({"scrub_files_per_run": 0}, 0),
                                              ({"scrub_files_per_run": 50}, 50)])
def test_an_entry_states_how_many_older_files_each_run_rehashes(entry, expected):
    assert I.scrub_files_per_run(entry) == expected


@pytest.mark.parametrize("value", [-1, 1001, "20", True])
def test_a_scrub_count_that_is_not_a_whole_number_in_range_is_refused(value):
    with pytest.raises(I.IntegrityConfigError, match="scrub_files_per_run"):
        I.scrub_files_per_run({"scrub_files_per_run": value})


def test_a_changed_older_backup_makes_the_run_critical_and_names_it(monkeypatch, catalog):
    asked = {}

    def scrub(**kwargs):
        asked.update(kwargs)
        return {"checked": 20, "match": 19, "missing": [],
                "mismatch": [{"server_id": "ACME-192-0-2-250", "file": "APPDB_FULL_20261020.bak"}]}

    monkeypatch.setattr(backup_module, "verify_backup_files", scrub)
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak")])
    assert asked["backup_id"] == "ACME_250_APPDB" and asked["limit"] == 20
    assert row["status"] == "DONE", "tonight's backup stands"
    assert row["level"] == "critical"
    assert "SCRUB: 1 stored backup file(s) changed after they were written" in row["message"]
    assert "APPDB_FULL_20261020.bak" in row["message"]


def test_an_unchanged_scrub_is_said_and_stays_quiet(monkeypatch, catalog):
    monkeypatch.setattr(backup_module, "verify_backup_files",
                        lambda **k: {"checked": 20, "match": 20, "mismatch": [], "missing": []})
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak")])
    assert row["level"] == "logging" and "20 older file(s) re-hashed, all unchanged" in row["message"]


def test_a_failed_run_does_not_scrub(monkeypatch, catalog):
    called = []
    monkeypatch.setattr(backup_module, "verify_backup_files", lambda **k: called.append(k) or {})
    _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak", sha="")])
    assert called == []


def test_a_file_gone_past_its_window_was_its_retentions_and_is_marked_pruned_not_gone(monkeypatch, catalog):
    """The backup scripts prune their own folders and tell the catalog nothing (0.35.0, 1.233). Read
    as "gone", three such files engaged the lockdown on a correct install; past its type's window a
    gone file is the window's - pruned, with the window named - and only one inside it is a signal."""
    job = _job()
    lines = [_receipt("A", "FULL", SHA_A, "/srv/old.bak", "/c/old.bak"),
             _receipt("B", "FULL", SHA_B, "/srv/new.bak", "/c/new.bak")]
    backup_module.record_in_catalog(catalog, job, _result(job, lines[:1]), job_run_id=1,
                                    started_at="2026-10-01T01:00:00Z", finished_at="2026-10-01T01:10:00Z")
    backup_module.record_in_catalog(catalog, job, _result(job, lines[1:]), job_run_id=2,
                                    started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:10:00Z")
    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", lambda *a, **k: {"files": [], "missing": []})
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: "2026-10-30T00:00:00Z")

    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    assert [m["file"] for m in summary["pruned"]] == ["old.bak"]
    assert [m["file"] for m in summary["missing"]] == ["new.bak"]
    rows = {r["file_name"]: r for r in catalog.backup_history(server_id="ACME-192-0-2-250")}
    assert rows["old.bak"]["state"] == "pruned" and "past its FULL window" in rows["old.bak"]["pruned_by"]


def test_a_file_the_host_cannot_read_is_hashed_inside_its_container(monkeypatch, catalog):
    """The runtime store's own backups sit in a docker VOLUME under /var/lib/docker, which the SSH
    user may not read: every scrub there said "checked 0" (2026-11-03). Refused on the host, the
    files are hashed inside the container by their own paths."""
    job = _job()
    backup_module.record_in_catalog(catalog, job, _result(job, [_receipt("A", "FULL", SHA_A, "/vol/a.bak", "/c/a.bak")]),
                                    job_run_id=1, started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:10:00Z")
    asked = []

    def file_checksum(command, request, **_kw):
        asked.append(request)
        if request["host"].get("runtime") != "docker":
            raise RuntimeError("sha256sum: /vol/a.bak: Permission denied")
        return {"files": [{"path": "/c/a.bak", "sha256": SHA_A, "size_bytes": 1}], "missing": []}

    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False, container_name="store")
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", file_checksum)
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: "2026-10-30T00:00:00Z")

    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    assert summary["checked"] == 1 and summary["match"] == 1 and summary["unreadable"] == []
    assert asked[-1]["host"]["container"] == "store" and asked[-1]["paths"] == ["/c/a.bak"]


def test_a_scrub_that_could_read_nothing_says_so(monkeypatch, catalog):
    monkeypatch.setattr(backup_module, "verify_backup_files", lambda **k: {
        "checked": 0, "match": 0, "mismatch": [], "missing": [],
        "unreadable": [{"file": "a.bak", "why": "ACME: Permission denied"}]})
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak")])
    assert row["level"] == "warning" and "SCRUB could not read 1 stored file(s): ACME: Permission denied" in row["message"]


def _unhashed_world(monkeypatch, catalog, *, read_size=1, read_mtime="2026-10-29T01:05:00Z", read_sha=SHA_B,
                    now="2026-10-29T01:30:00Z", window=1500, replaced=True, locked=False, deletes=None,
                    delete_status="deleted", backup_dir="/c"):
    """One file its run hashed and one whose hash step failed (verdict hash_failed, no checksum), the scrub
    reading both on their server - the second at ``read_size`` bytes, last written at ``read_mtime`` - at ``now``,
    its backup having ended at 01:10:00Z and its entry's late_hash_window_seconds ``window``. ``replaced``: a
    later full run ended DONE (the one that stands in for a file never proven); ``deletes`` collects each
    ``delete-verified-file`` request, answered ``delete_status``. The script writes into ``backup_dir`` (``/c``, inside
    its container), which its server names ``/srv``."""
    job = dataclasses.replace(_job(), late_hash_window_seconds=window, backup_dir=backup_dir)
    rows = [{"backup_id": job.backup_id, "server_id": job.server_id, "database_name": "A", "engine": "sqlserver",
             "file_name": name, "file_type": "FULL", "file_path": f"/c/{name}", "host_path": f"/srv/{name}",
             "backup_started_at": "2026-10-29T01:00:00Z", "backup_ended_at": "2026-10-29T01:10:00Z",
             "size_bytes": 1, "checksum_after_backup": sha, "verdict": "ok" if sha else "hash_failed",
             "engine_verify": "passed", "on_disk": 1} for name, sha in (("hashed.bak", SHA_A), ("unhashed.bak", None))]
    catalog.record_backup(run={"backup_id": job.backup_id, "server_id": job.server_id, "engine": "sqlserver",
                               "level": "full", "started_at": "2026-10-29T01:00:00Z", "status": "ERROR"}, files=rows)
    if replaced:
        catalog.record_backup(run={"backup_id": job.backup_id, "server_id": job.server_id, "engine": "sqlserver",
                                   "level": "full", "started_at": "2026-10-29T01:20:00Z",
                                   "ended_at": "2026-10-29T01:25:00Z", "status": "DONE"}, files=[])

    def delete_verified(command, request, **_kw):
        assert command == "delete-verified-file"
        (deletes if deletes is not None else []).append(request)
        return True, {"file": {"status": delete_status, "reason": "" if delete_status == "deleted"
                               else "its sha256 is not the one stated"}}, ""

    def file_checksum(command, request, **_kw):
        return {"files": [{"path": "/srv/hashed.bak", "sha256": SHA_A, "size_bytes": 1,
                           "mtime_utc": "2026-10-29T01:04:00Z"},
                          {"path": "/srv/unhashed.bak", "sha256": read_sha, "size_bytes": read_size,
                           "mtime_utc": read_mtime}], "missing": []}

    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", file_checksum)
    monkeypatch.setattr(backup_module.common_cli, "run_allowing_failure", delete_verified)
    monkeypatch.setattr(backup_module.lockdown_store, "lockdown_on", lambda *_a, **_k: locked)
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: now)
    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")
    return summary, {r["file_name"]: r for r in catalog.backup_history(server_id=job.server_id)}, job


def test_a_hash_step_its_run_could_not_finish_is_finished_by_the_next_pass_and_the_file_goes_on(monkeypatch, catalog):
    """2.2, 1.621 (ACME_ORACLE8I_198_51_100_235_EXP, 2026-12-14): the SMB1 read hashing a 6 GB dump was reset,
    the run said its hash step failed (verdict hash_failed), and the file stayed so: never offloaded, never
    encrypted, and the scrub, holding it to a stored nothing, called it changed - CRITICAL on every run after.
    The answer says which step failed, so the next pass finishes that step: the file read at the size its
    script stated, last written before its backup ended, takes that hash as its first - and goes on.

    2.2.0.1 (the operator, 2026-12-17): only within its entry's late_hash_window_seconds - here 20 minutes after its
    backup ended, inside 1500 s - and the row says how late: ``checksum_late_gap_seconds``."""
    summary, rows, job = _unhashed_world(monkeypatch, catalog)

    assert summary["mismatch"] == [] and summary["unhashed"] == [] and summary["discarded"] == []
    assert summary["hashed_late"] == [{"server_id": job.server_id, "file": "unhashed.bak",
                                       "host_path": "/srv/unhashed.bak", "sha256": SHA_B,
                                       "gap_seconds": 1200, "window_seconds": 1500}]
    assert summary["checked"] == 2 and summary["match"] == 2, "then checked against it like any other"
    row = rows["unhashed.bak"]
    assert (row["checksum_after_backup"], row["verdict"], row["state"]) == (SHA_B, "ok", "present")
    assert row["checksum_taken_late_at"], "that it was late is recorded"
    assert row["checksum_late_gap_seconds"] == 1200, "and how late: from its backup's end to the hash"
    assert [r["file_name"] for r in catalog.files_to_offload(backup_id=job.backup_id)] == ["hashed.bak", "unhashed.bak"]
    assert catalog.verify_row_chain(backup_id=job.backup_id)["broken"] == 0, "the row hash is the row as written"


@pytest.mark.parametrize("read, why", [
    ({"read_size": 2}, "read at 2 bytes, its script stated 1"),
    ({"read_mtime": "2026-10-29T02:00:00Z"}, "after its backup ended"),
    ({"read_mtime": None}, "no modified time read"),
])
def test_a_file_no_longer_the_one_its_run_wrote_is_never_given_a_hash_and_says_why(monkeypatch, catalog, read, why):
    summary, rows, _job_ = _unhashed_world(monkeypatch, catalog, **read)
    assert summary["mismatch"] == [] and summary["hashed_late"] == []
    [unhashed] = summary["unhashed"]
    assert unhashed["file"] == "unhashed.bak" and why in unhashed["reason"]
    row = rows["unhashed.bak"]
    assert (row["checksum_after_backup"], row["verdict"], row["last_check_result"]) == (None, "hash_failed", None)


def test_a_first_checksum_is_never_taken_twice(catalog):
    job = _job()
    catalog.record_backup(run={"backup_id": job.backup_id, "server_id": job.server_id, "engine": "sqlserver",
                               "started_at": "2026-10-29T01:00:00Z", "status": "DONE"},
                          files=[{"backup_id": job.backup_id, "server_id": job.server_id, "database_name": "A",
                                  "engine": "sqlserver", "file_name": "a.bak", "file_type": "FULL",
                                  "file_path": "/c/a.bak", "host_path": "/srv/a.bak",
                                  "backup_ended_at": "2026-10-29T01:10:00Z", "size_bytes": 1,
                                  "checksum_after_backup": SHA_A, "verdict": "ok", "on_disk": 1}])
    [row] = catalog.backup_history(server_id=job.server_id)
    answer = catalog.take_late_checksum(row["file_id"], sha256=SHA_B, size_bytes=1, mtime_utc="2026-10-29T01:00:00Z",
                                        window_seconds=1500, now="2026-10-29T01:20:00Z")
    assert answer["taken"] is False and "its run took its checksum" in answer["reason"]
    assert catalog.backup_history(server_id=job.server_id)[0]["checksum_after_backup"] == SHA_A


# --------------------------------------------------------------------------- #
# The late hash's window (2.2.0.1)
# --------------------------------------------------------------------------- #
def test_a_file_read_past_its_window_is_deleted_at_its_source_unproven_and_never_offloaded(monkeypatch, catalog):
    """2.2.0.1 (the operator, 2026-12-17, on LBR_FULL_20261214_185900Z.dmp - hashed 48 hours after its backup, then
    copied, encrypted and released: *why hash a file of unknown origin late? It should be deleted*). What a late
    read proves is the size and an older modified time, not that nothing touched the file while it lay unproven. Past
    the entry's late_hash_window_seconds the file is deleted where it lies - held to the bytes and sha256 just read -
    never offloaded, never restored, and the run that stands in for it is named."""
    deletes: list = []
    summary, rows, job = _unhashed_world(monkeypatch, catalog, now="2026-10-29T02:00:00Z", deletes=deletes)

    assert summary["hashed_late"] == [] and summary["unhashed"] == [] and summary["mismatch"] == []
    [gone] = summary["discarded"]
    assert gone["file"] == "unhashed.bak" and gone["deleted"] is True
    assert (gone["gap_seconds"], gone["window_seconds"]) == (3000, 1500)
    assert gone["replaced_by_run_id"] is not None and gone["replaced_by_started_at"] == "2026-10-29T01:20:00Z"
    assert f"replaced by run {gone['replaced_by_run_id']}" in gone["reason"]
    assert deletes == [{"host": deletes[0]["host"], "path": "/srv/unhashed.bak", "file_name": "unhashed.bak",
                        "size_bytes": 1, "sha256": SHA_B, "must_be_under": "/srv", "timeout_seconds": 3600}]
    row = rows["unhashed.bak"]
    assert (row["state"], row["verdict"], row["checksum_after_backup"]) == ("pruned", "hash_failed", None)
    assert "late_hash_window_seconds (1500 s)" in row["pruned_by"] and "never offloaded" in row["pruned_by"]
    assert row["checksum_taken_late_at"] is None and row["checksum_late_gap_seconds"] is None
    assert [r["file_name"] for r in catalog.files_to_offload(backup_id=job.backup_id)] == ["hashed.bak"]


def test_a_run_whose_scrub_deleted_an_unproven_file_is_a_warning_that_names_it(monkeypatch, catalog):
    """Not a change - nothing was stored to change from - and not silence either: a backup that will never be
    offloaded or restored is a warning, the file and the run standing in for it in the message (2.2.0.1)."""
    gone = {"server_id": "ACME-192-0-2-250", "file": "a.dmp", "host_path": "/srv/a.dmp", "gap_seconds": 3600,
            "window_seconds": 1500, "deleted": True, "replaced_by_run_id": 7,
            "replaced_by_started_at": "2026-10-29T02:00:00Z",
            "reason": "deleted at its source (deleted); replaced by run 7 (started 2026-10-29T02:00:00Z)"}
    monkeypatch.setattr(backup_module, "verify_backup_files", lambda **k: {
        "checked": 0, "match": 0, "mismatch": [], "missing": [], "discarded": [gone]})
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak")])
    assert row["status"] == "DONE" and row["level"] == "warning"
    assert "SCRUB: 1 file(s) never hashed within late_hash_window_seconds: a.dmp" in row["message"]
    assert "replaced by run 7" in row["message"]
    assert row["metadata"]["scrub"]["discarded_count"] == 1


def test_a_window_of_zero_never_hashes_late(monkeypatch, catalog):
    summary, rows, _job_ = _unhashed_world(monkeypatch, catalog, now="2026-10-29T01:10:01Z", window=0)
    assert summary["hashed_late"] == [] and [g["file"] for g in summary["discarded"]] == ["unhashed.bak"]
    assert rows["unhashed.bak"]["state"] == "pruned"


def test_a_file_past_its_window_with_no_run_to_stand_in_says_so(monkeypatch, catalog):
    summary, rows, _job_ = _unhashed_world(monkeypatch, catalog, now="2026-10-29T02:00:00Z", replaced=False)
    [gone] = summary["discarded"]
    assert gone["deleted"] is True and gone["replaced_by_run_id"] is None
    assert "no later run of its level has ended DONE yet" in gone["reason"]
    assert "no later run of its level has ended DONE yet" in rows["unhashed.bak"]["pruned_by"]


@pytest.mark.parametrize("world, why", [
    ({"locked": True}, "a lockdown is on"),
    ({"backup_dir": "/elsewhere"}, "is not a file of /elsewhere"),
    ({"delete_status": "refused"}, "delete refused - its sha256 is not the one stated"),
])
def test_a_file_past_its_window_that_cannot_be_deleted_now_stays_and_says_why(monkeypatch, catalog, world, why):
    """Never while a lockdown is on (a delete at the source is what it stops), never outside its entry's backup
    folder, never on a host that refuses the delete: the file stays as it was - still hash_failed, never offloaded
    - and the next scrub tries again."""
    deletes: list = []
    summary, rows, job = _unhashed_world(monkeypatch, catalog, now="2026-10-29T02:00:00Z", deletes=deletes, **world)
    [gone] = summary["discarded"]
    assert gone["deleted"] is False and why in gone["reason"]
    if "delete_status" not in world:
        assert deletes == [], "nothing was asked of the host"
    row = rows["unhashed.bak"]
    assert (row["state"], row["verdict"], row["pruned_by"]) == ("present", "hash_failed", None)
    assert [r["file_name"] for r in catalog.files_to_offload(backup_id=job.backup_id)] == ["hashed.bak"]


def test_a_row_hashed_late_before_the_gap_was_kept_is_given_its_gap(catalog):
    """Catalog schema 19 fills the gap of a row hashed late before it, from the two moments the row holds - on the
    estate, LBR_FULL_20261214_185900Z.dmp: 172164 s."""
    job = _job()
    catalog.record_backup(run={"backup_id": job.backup_id, "server_id": job.server_id, "engine": "sqlserver",
                               "started_at": "2026-12-14T18:59:00Z", "status": "ERROR"},
                          files=[{"backup_id": job.backup_id, "server_id": job.server_id, "database_name": "LBR",
                                  "engine": "sqlserver", "file_name": "a.dmp", "file_type": "FULL",
                                  "file_path": "/c/a.dmp", "host_path": "/srv/a.dmp",
                                  "backup_ended_at": "2026-12-14T19:30:34Z", "size_bytes": 1,
                                  "checksum_after_backup": None, "verdict": "hash_failed", "on_disk": 1}])
    [row] = catalog.backup_history(server_id=job.server_id)
    assert catalog.take_late_checksum(row["file_id"], sha256=SHA_B, size_bytes=1, mtime_utc="2026-12-14T19:10:00Z",
                                      window_seconds=604800, now="2026-12-16T19:19:58Z")["taken"]
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET checksum_late_gap_seconds = NULL WHERE file_id = ?", (row["file_id"],))
        conn.commit()
    catalog.initialize(force=True)
    assert catalog.backup_history(server_id=job.server_id)[0]["checksum_late_gap_seconds"] == 172164


def test_a_file_deleted_unproven_is_a_line_that_names_the_run_standing_in_for_it():
    from dbabrain.backup_restore import backup_messages as BM

    item = SimpleNamespace(backup_id="ACME_EXP", server_id="ACME", backup_dir="D:/b", label="exp",
                           server_metadata=None, db_type="oracle")
    scrub = {"mismatch": [], "missing": [],
             "hashed_late": [{"file": "a.trn", "gap_seconds": 900, "window_seconds": 1500}],
             "discarded": [{"file": "LBR_FULL_20261214_185900Z.dmp", "deleted": True, "gap_seconds": 172164,
                            "window_seconds": 1500, "replaced_by_run_id": 24305,
                            "reason": "deleted at its source (deleted); replaced by run 24305 (started "
                                      "2026-12-14T20:02:11Z)"}]}
    text = "\n".join(BM.backup_done(item, step_row("backup_done", 3, "Backup on ACME done"), result=SimpleNamespace(status="done", error_text=""),
                                    started_at="2026-12-15T12:37:06Z", finished_at="2026-12-15T12:59:32Z",
                                    catalog_summary={"files": 1, "verified": 1}, scrub=scrub, anomalies=[],
                                    markers=[], server_metadata=None)["flow_lines"])
    assert "a.trn (900 s after its backup ended)" in text
    assert "deleted unproven: LBR_FULL_20261214_185900Z.dmp" in text and "replaced by run 24305" in text
    assert "(1500 s; read 172164 s after its backup ended)" in text
    assert "stored backups changed" not in text


def test_the_late_hash_and_the_unhashed_are_lines_of_their_own_never_a_change():
    from dbabrain.backup_restore import backup_messages as BM

    item = SimpleNamespace(backup_id="ACME_EXP", server_id="ACME", backup_dir="D:/b", label="exp",
                           server_metadata=None, db_type="oracle")
    scrub = {"mismatch": [], "missing": [], "hashed_late": [{"file": "LBR_FULL_20261214_185900Z.dmp", "gap_seconds": 600,
                                                              "window_seconds": 1500}],
             "unhashed": [{"file": "b.dmp", "reason": "no modified time read"}]}
    lines = BM.backup_done(item, step_row("backup_done", 3, "Backup on ACME done"), result=SimpleNamespace(status="done", error_text=""),
                           started_at="2026-12-15T12:37:06Z", finished_at="2026-12-15T12:59:32Z",
                           catalog_summary={"files": 1, "verified": 1}, scrub=scrub, anomalies=[], markers=[],
                           server_metadata=None)["flow_lines"]
    text = "\n".join(lines)
    assert "stored backups changed" not in text
    assert ("✅ hash step finished late: 1 - LBR_FULL_20261214_185900Z.dmp (600 s after its backup ended) "
            "(offloaded next)") in text
    assert "⚠ stored backups never hashed: 1 - b.dmp: no modified time read" in text


def test_a_file_the_offload_released_after_the_listing_is_pruned_not_gone(monkeypatch, catalog):
    """The lockdown of 2026-12-03 17:29:53Z (1.508): the scrub listed three of the store's WAL segments,
    the offload released them at source (their copies verified on the repository) at 17:29:36-40Z, and
    the scrub hashed them at 17:29:42Z - gone, three of them, a lockdown for 34 hours. Released between
    the listing and the hashing, a file is the offload's, as its row already says; a file gone with no
    such row is still the signal."""
    wal = _job(backup_id="ACME_PG_WAL", db_type="postgresql", job="wal", level="log")
    backup_module.record_in_catalog(catalog, wal, _result(wal, [
        _receipt("cluster", "WAL", SHA_A, "/srv/wal/released", "/c/wal/released"),
        _receipt("cluster", "WAL", SHA_B, "/srv/wal/lost", "/c/wal/lost")]),
        job_run_id=1, started_at="2026-12-03T16:50:00Z", finished_at="2026-12-03T16:50:05Z")
    released_by = "offload: released after its copy was verified"

    def file_checksum(command, request, **_kw):
        # The offload's release lands while the scrub is between its listing and its hashing.
        [row] = [r for r in catalog.files_to_check(backup_id="ACME_PG_WAL") if r["file_name"] == "released"]
        catalog.set_backup_file(row["file_id"], offload_state="verified", offload_verified_at="2026-12-03T17:04:17Z",
                                offload_server_id="ACME-REPO", offload_path="/repo/wal/released.age", offload_run_id=restore_run(catalog, 7))
        catalog.set_backup_file(row["file_id"], state="pruned", on_disk=0,
                                source_deleted_at="2026-12-03T17:29:36Z", pruned_by=released_by)
        return {"files": [], "missing": ["/srv/wal/released", "/srv/wal/lost"]}

    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [wal])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", file_checksum)
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: "2026-12-03T17:29:42Z")

    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x", backup_id="ACME_PG_WAL")

    assert summary["pruned"] == [{"server_id": "ACME-192-0-2-250", "file": "released", "why": released_by}]
    assert [m["file"] for m in summary["missing"]] == ["lost"], "a file gone with no release is still the signal"
    rows = {r["file_name"]: r for r in catalog.backup_history(server_id="ACME-192-0-2-250")}
    assert rows["released"]["state"] == "pruned" and rows["released"]["pruned_by"] == released_by
    assert rows["released"]["last_check_result"] != "missing", "no check is recorded against a released file"


def test_a_wal_segment_before_the_oldest_kept_base_was_the_cleanups(monkeypatch, catalog):
    """pg_archivecleanup cuts the archive at the oldest kept base's START WAL - by position, not by
    age - so twenty segments well inside their 7-day window went at once and the scrub engaged the
    lockdown on them (2026-11-03). Before the oldest kept full base they are pruned; after it, gone."""
    base = _job(db_type="postgresql", job="database")
    wal = _job(backup_id="ACME_PG_WAL", db_type="postgresql", job="wal", level="log")
    backup_module.record_in_catalog(catalog, wal, _result(wal, [
        _receipt("cluster", "WAL", SHA_A, "/srv/wal/old", "/c/wal/old"),
        _receipt("cluster", "WAL", SHA_B, "/srv/wal/new", "/c/wal/new")]),
        job_run_id=1, started_at="2026-10-29T01:00:00Z", finished_at="2026-10-29T01:00:05Z")
    backup_module.record_in_catalog(catalog, base, _result(base, [
        _receipt("cluster", "FULL_BASE", SHA_A, "/srv/base/20261101T010000Z_FULL", "/c/base/20261101T010000Z_FULL")]),
        job_run_id=2, started_at="2026-10-31T18:00:00Z", finished_at="2026-10-31T19:00:00Z")
    # The second WAL segment ended after the base began: it must still be there.
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET backup_ended_at = '2026-11-01T00:00:00Z' WHERE file_name = 'new'")
    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [base, wal])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", lambda *a, **k: {
        "files": [{"path": "/srv/base/20261101T010000Z_FULL/backup_manifest", "sha256": SHA_A, "size_bytes": 1}], "missing": []})
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: "2026-11-03T00:00:00Z")

    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x", backup_id="ACME_PG_WAL")

    assert [m["file"] for m in summary["pruned"]] == ["old"]
    assert "pg_archivecleanup" in summary["pruned"][0]["why"]
    assert [m["file"] for m in summary["missing"]] == ["new"]


def _oracle_logs(monkeypatch, catalog, now, **check):
    """A database with two level 0 (2026-12-15 at change 6464223, 2026-12-20 at 16961337), and logs all backed up on 2026-12-24 whose
    files are gone, named by what is in them."""
    import dataclasses

    base, logs = (dataclasses.replace(job, cleanup_retention=14 * 86400) for job in (
        _job(backup_id="ACME_DB", db_type="oracle", job="database"),
        _job(backup_id="ACME_ARCH", db_type="oracle", job="archivelog", level="log")))
    if not catalog.backup_history(server_id="ACME-192-0-2-250"):
        for number, (day, change) in enumerate((("2026-12-15", "6464223"), ("2026-12-20", "16961337")), 1):
            backup_module.record_in_catalog(catalog, base, _result(base, [_receipt("ORCL", "RMAN_L0", SHA_A, f"/b/l0_{number}", f"/b/l0_{number}")]),
                                            job_run_id=number, started_at=f"{day}T09:25:00Z", finished_at=f"{day}T09:32:00Z")
            with catalog.connect() as conn:
                conn.execute("UPDATE backup_files SET chain_checkpoint = ?, chain_timeline = '7' WHERE file_name = ?", (change, f"l0_{number}"))
        gone = {"before": ("3241903", "7"), "at_it": ("6464223", "7"), "after": ("6464224", "7"), "between": ("9764355", "7"),
                "another_life": ("3241903", "6"), "no_place": (None, "7")}
        backup_module.record_in_catalog(catalog, logs, _result(logs, [_receipt("ORCL", "ARCHIVELOG", SHA_B, f"/b/{name}", f"/b/{name}") for name in gone]),
                                        job_run_id=9, started_at="2026-12-24T17:41:00Z", finished_at="2026-12-24T17:42:00Z")
        with catalog.connect() as conn:
            for name, (last, incarnation) in gone.items():
                conn.execute("UPDATE backup_files SET chain_last = ?, chain_timeline = ? WHERE file_name = ?", (last, incarnation, name))
    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [base, logs])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", lambda *a, **k: {"files": [], "missing": []})
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: now)
    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x", backup_id="ACME_ARCH", **check)
    return {one["file"]: one["why"] for one in summary["pruned"]}, {one["file"] for one in summary["missing"]}


def test_an_old_log_backed_up_late_is_its_recovery_windows_and_not_an_attacks(monkeypatch, catalog):
    """RMAN calls a log obsolete by what is in it: the first logs of a database, backed up on 2026-12-24, went on 2026-12-30, and dbabrain
    stopped every delete on the estate over them. Before the level 0 the window starts from they are pruned; one that ends after it,
    of another incarnation, or whose place nobody knows, is still gone."""
    pruned, gone = _oracle_logs(monkeypatch, catalog, "2026-12-30T05:44:00Z")
    assert set(pruned) == {"before", "at_it"} and gone == {"after", "between", "another_life", "no_place"}
    assert pruned["before"].startswith("recovery window (") and "14.0 days" in pruned["before"] and "checkpoint 6464223" in pruned["before"]


def test_a_file_called_gone_is_looked_at_again_only_when_a_person_asks(monkeypatch, catalog):
    pruned, gone = _oracle_logs(monkeypatch, catalog, "2026-12-30T05:44:00Z")
    assert _oracle_logs(monkeypatch, catalog, "2026-12-30T06:00:00Z") == ({}, set()), "a loss is said once"
    # Three days later the window starts from the second level 0, and what ends before it is needed by nothing.
    pruned, gone = _oracle_logs(monkeypatch, catalog, "2027-01-03T12:00:00Z", found_missing=True)
    assert set(pruned) == {"after", "between"} and gone == {"another_life", "no_place"}


def test_a_gone_file_is_held_to_every_window_that_prunes_its_folder(monkeypatch, catalog):
    """FULL, DIFF and LOG are often three entries writing ONE folder, and each script prunes the
    folder with its own window: the LOG entry's 7 days cut the FULL entry's files. Held only to its
    own entry's 14 days, a 10-day-old FULL gone read as an attack; held to every window that reaches
    the folder, it is the LOG job's retention."""
    import dataclasses

    full = dataclasses.replace(_job(backup_id="ACME_FULL", job="full"), cleanup_retention=14 * 86400)
    log = dataclasses.replace(_job(backup_id="ACME_LOG", job="log", level="log"), cleanup_retention=7 * 86400)
    backup_module.record_in_catalog(catalog, full, _result(full, [_receipt("A", "FULL", SHA_A, "/srv/a.bak", "/c/a.bak")]),
                                    job_run_id=1, started_at="2026-10-24T01:00:00Z", finished_at="2026-10-24T01:10:00Z")
    target = SimpleNamespace(host="192.0.2.10", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [full, log])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", lambda *a, **k: {"files": [], "missing": []})
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: "2026-11-03T00:00:00Z")

    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    assert [m["file"] for m in summary["pruned"]] == ["a.bak"] and summary["missing"] == []


@pytest.mark.parametrize("word", ["error", "fail", "FAILED_PARTIAL", "skipped"])
def test_a_verify_word_the_reader_does_not_know_is_not_a_pass(word):
    # 2.2, 1.615: any verify= outside passed / failed / not_run was read as not_run, and the file graded ok.
    line = _line("X", "FULL", "/b/x.bak", size=10, verify=word)
    [item] = I.parse_file_lines(line)

    assert item["engine_verify"] == "failed"
    assert word.lower() in item["engine_verify_text"]
    assert I.file_verdict(item) == "verify_failed"
