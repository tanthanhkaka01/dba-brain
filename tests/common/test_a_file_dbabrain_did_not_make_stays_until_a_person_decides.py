"""A file that dbabrain did not make is never removed by it: a person decides about each, and removes it by hand.

What a file is for is not in its age, and seldom in its name. Three backups taken before and after a rollback lay in an entry's folder, one of
them in ``FULL``; the retention went by age and ending and would have taken them. A file nobody could explain, taken for a leftover, was kept
on purpose: it lay on a bad block of the disk, so that nothing else would be written there.

Two halves. **Every deletion is accounted for:** each line of a shipped backup or restore script that removes something is named here with whose
it is, so a new one cannot come in unseen. **And they are run:** the scripts' own lines, in a real shell, over folders that hold what people put
beside backups. SQL Server's and Oracle's are run in their own files (``test_sqlserver_folders_are_pruned_by_their_own_window``,
``test_an_oracle_backup_removes_only_its_own``); PostgreSQL's here.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from dbabrain import common

ROOT = Path(common.__file__).parent
PG = ROOT / "backup_scripts" / "postgresql"
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = str(GIT_BASH) if GIT_BASH.is_file() else shutil.which("bash")
needs_bash = pytest.mark.skipif(not BASH, reason="the scripts are shell")
DAY = 86400

# ----------------------------------------------------------------------------------------------- every deletion, and whose it is
DELETES = re.compile(r"\brm -r?f\b|\bfind\b.*-delete\b|\s-delete\b|\bRemove-Item\b|\bDELETE (?:NOPROMPT|FORCE|EXPIRED|OBSOLETE|BACKUP|ARCHIVELOG|COPY)|"
                     r"\bpg_archivecleanup\b|\bxp_delete_file\b|\bunlink\b|\bshred\b|\bos\.remove\b|\brmtree\b|\.Delete\(", re.IGNORECASE)
_RUN_FILE = ('"$run_file"', "this run's own pid file")
_STAGED = ('exec -u 0 "$target_container" rm -rf "$backup_dir"', "the copy of an earlier run inside the target container, never a mount")
#: ``script: [(words of the line, whose it is that goes)]``. A deletion that names nobody is not added here: it is not written.
ACCOUNTED = {
    "backup_scripts/oracle/oracle_rman_archivelog.sh": [
        _RUN_FILE,
        ("DELETE NOPROMPT EXPIRED ARCHIVELOG ALL;", "records of archived logs that are gone from the disk"),
        ("DELETE NOPROMPT ARCHIVELOG ALL BACKED UP 1 TIMES TO DEVICE TYPE DISK", "the database's archived logs, each backed up"),
        ("by_number 'DELETE NOPROMPT BACKUPSET'", "backup sets by number, chosen by this tool's own tags")],
    "backup_scripts/oracle/oracle_rman_database.sh": [
        _RUN_FILE,
        ("by_number 'DELETE NOPROMPT BACKUPSET'", "backup sets by number, chosen by this tool's own tags"),
        ("own_set_keys \"p.status = 'X'\" | by_number 'DELETE NOPROMPT EXPIRED BACKUPSET'", "records of this tool's sets that are gone"),
        ("by_number 'DELETE NOPROMPT ARCHIVELOG' | remove_own", "the database's archived logs that RMAN calls obsolete")],
    "backup_scripts/postgresql/pg_archive_wal.sh": [
        _RUN_FILE,
        ("pg_archivecleanup", "PostgreSQL's own cleaner of its archive: segment names alone"),
        ("grep -E '${own_history}'", "backup-history files, by PostgreSQL's name for them"),
        ("-maxdepth 1 -type f \\( -name '${own_wal}'", "the archive's files, by PostgreSQL's segment name")],
    "backup_scripts/postgresql/pg_basebackup_database.sh": [
        _RUN_FILE,
        ("run_db \"rm -rf '${target}'\"", "the folder this very run made and could not finish"),
        ('rm -rf "\\$old"', "base folders of this script's own name")],
    "backup_scripts/sqlserver/mssql_backup_database.ps1": [
        ("Remove-Item -LiteralPath $runFile", "this run's own pid file"),
        ("Remove-Item -LiteralPath $file.FullName", "a query's temporary file; backups of this script's own name")],
    "backup_scripts/sqlserver/mssql_backup_database.sh": [
        _RUN_FILE,
        ('! -samefile "$5" -delete', "backups of this script's own name, by type"),
        ('! -samefile "$4" -delete', "backups of this script's own name")],
    "backup_scripts/stop/backup_stop.ps1": [("Remove-Item -LiteralPath $runFile", "the stopped run's pid file")],
    "backup_scripts/stop/backup_stop.sh": [('rm -f "$run_file"', "the stopped run's pid file")],
    "restore_scripts/oracle/oracle_rman_restore.sh": [_STAGED],
    "restore_scripts/sqlserver/mssql_restore.sh": [_STAGED],
    "restore_scripts/postgresql/pg_restore_basebackup.sh": [
        _STAGED,
        ("rm -rf '${staging}'", "the restore's own work folder"), ("rm -rf '${unpacked}'", "the restore's own work folder"),
        ('find "$host_pgdata" -mindepth 1 -delete', "the data folder of the target that the entry says is replaced"),
        ("rm -rf '${pgdata}'/*", "the data folder of the target that the entry says is replaced")],
}


def _deletions() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for folder in ("backup_scripts", "restore_scripts"):
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix in (".sh", ".ps1", ".sql", ".py", ".rman"):
                lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
                hits = [line for line in lines if DELETES.search(line) and not line.startswith(("#", "--"))]
                if hits:
                    found[path.relative_to(ROOT).as_posix()] = hits
    return found


def test_every_deletion_of_a_shipped_script_is_accounted_for_with_whose_file_goes():
    unaccounted = [f"{script}: {line[:160]}" for script, lines in _deletions().items() for line in lines
                   if not any(words in line for words, _whose in ACCOUNTED.get(script, []))]
    assert not unaccounted, "a deletion nobody named the owner of - say whose files it takes, and run it over files of somebody else"


def test_no_account_is_left_of_a_deletion_that_is_gone():
    found = _deletions()
    assert not [f"{script}: {words}" for script, accounts in ACCOUNTED.items() for words, whose in accounts
                if not whose or not any(words in line for line in found.get(script, []))]


def test_no_sweep_of_backups_goes_by_an_ending_or_by_every_name():
    """The three forms that took somebody else's: ``*.bak`` and ``*.trn`` by age, ``*_FULL``, every file of a folder."""
    for script, lines in _deletions().items():
        if script.startswith("backup_scripts/"):
            text = (ROOT / script).read_text(encoding="utf-8")
            assert "/*_FULL" not in text and "/*_INCR" not in text, script
        for line in lines:
            assert not re.search(r"-name '?\"?\*\.(bak|trn)", line), f"{script}: {line}"
            if "-delete" in line and "host_pgdata" not in line and "samefile" not in line:
                assert "-name" in line, f"{script}: {line}"


# ----------------------------------------------------------------------------------------------- PostgreSQL, run
#: What people put beside base backups: a copy before a change, one with a date first, a folder of their own.
FOLDERS_OF_OTHERS = ("20260105_before_rollback_FULL", "2026_FULL", "0_by_hand_INCR", "TRUOC_ROLLBACK_FULL", "20260105T010101_FULL",
                     "20260105T010101Z_FULL.kept", "20260105T010101Z_FULL_copy_FULL", "zz_newest_FULL", "zzz_newest_INCR", "notes")
#: ... and beside archived logs. ``a.backup`` is shorter than the name the old cut compared.
FILES_OF_OTHERS = ("a.backup", "hr.backup", "before_rollback.backup", "20260105.backup", "READ_ME.txt", "schema.sql", "hr_before_upgrade.dump",
                   "00000001000000000000000G", "0000000100000000000001", "kept/000000010000000000000001")


def _definitions(script: str) -> str:
    """What the script calls its own, as it defines it."""
    return "\n".join(re.findall(r"^own_\w+=.*$", (PG / script).read_text(encoding="utf-8"), re.MULTILINE))


def _posix(path: Path) -> str:
    text = path.as_posix()
    return f"/{text[0].lower()}{text[2:]}" if os.name == "nt" else text


def _shell(tmp_path: Path, *lines: str) -> str:
    run = tmp_path / "run.sh"
    run.write_text("\n".join(("set -u", 'run_db() { PATH="$PWD/bin:$PATH" bash -c "$1"; }', 'die() { echo "DIE $*" >&2; exit 3; }', *lines)) + "\n",
                   encoding="utf-8", newline="\n")
    done = subprocess.run([BASH, "run.sh"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert done.returncode == 0 and not done.stderr, done.stderr
    return done.stdout


def _aged(path: Path, days: float = 60) -> None:
    then = time.time() - days * DAY
    os.utime(path, (then, then))


def _between(text: str, start: str, end: str) -> str:
    at = text.index(start)
    return text[at:text.index(end, at)]


@pytest.fixture
def base(tmp_path):
    """An old chain of this script's own and its newest one, among the folders of others."""
    folder = tmp_path / "base"
    for name in ("20260101T010000Z_FULL", "20260102T010000Z_INCR", "20991231T010000Z_FULL", *FOLDERS_OF_OTHERS):
        (folder / name).mkdir(parents=True)
        (folder / name / "base.tar.zst").write_bytes(b"x")
        _aged(folder / name)
    return folder


@needs_bash
def test_a_base_sweep_takes_its_own_old_chain_and_no_folder_of_somebody_else(tmp_path, base):
    text = (PG / "pg_basebackup_database.sh").read_text(encoding="utf-8")
    said = _shell(tmp_path, f"base_dir='{_posix(base)}'", _definitions("pg_basebackup_database.sh"), "retention_window='7 days ago'; sweep_bases=1",
                  _between(text, "cleanup=$(cat <<CLEANUP", "\n# --- Who may read"))

    assert sorted(item.name for item in base.iterdir()) == sorted(("20991231T010000Z_FULL", *FOLDERS_OF_OTHERS))
    assert said.count("retention: removing") == 2, "its own old full and the incremental on it"
    assert all((base / name / "base.tar.zst").is_file() for name in FOLDERS_OF_OTHERS), "whole, not emptied"


@needs_bash
def test_an_incremental_is_never_built_on_a_folder_of_somebody_else(tmp_path, base):
    text = (PG / "pg_basebackup_database.sh").read_text(encoding="utf-8")
    [line] = [line for line in text.splitlines() if line.startswith("latest=")]
    said = _shell(tmp_path, f"base_dir='{_posix(base)}'", _definitions("pg_basebackup_database.sh"), line, 'echo "${latest##*/}"')
    assert said.strip() == "20991231T010000Z_FULL", "the newest of its own, though two of others sort after it"


def _wal_cleaning(tmp_path: Path, *, base_dir: Path, archivecleanup_does_history: bool = False) -> str:
    """The script's whole cleaning of the archive, with a ``pg_archivecleanup`` that says what it was asked and removes nothing."""
    text = (PG / "pg_archive_wal.sh").read_text(encoding="utf-8")
    tool = tmp_path / "bin" / "pg_archivecleanup"
    tool.parent.mkdir(exist_ok=True)
    tool.write_text("#!/bin/sh\n[ \"$1\" = --help ] && { echo '" + ("--clean-backup-history" if archivecleanup_does_history else "usage") + "'; exit 0; }\n"
                    "echo \"asked: $*\"\n", encoding="utf-8", newline="\n")
    tool.chmod(0o755)
    return _shell(tmp_path, f"wal_dir='{_posix(tmp_path / 'wal')}'; base_dir='{_posix(base_dir)}'; wal_window=''; age_test='-mtime +7'",
                  _definitions("pg_archive_wal.sh"), _between(text, 'oldest_base="$(run_db', "\n# --- Who may read what lies there"))


@pytest.fixture
def wal(tmp_path):
    """The archive: segments and a backup-history file of PostgreSQL's, two months old, among the files of others as old."""
    folder = tmp_path / "wal"
    for name in ("000000010000000000000001", "000000010000000000000002", "000000010000000000000002.00000028.backup", "000000010000000000000003.partial",
                 *FILES_OF_OTHERS):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
        _aged(folder / name)
    return folder


def _files(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())


@needs_bash
def test_an_archive_with_no_base_backup_yet_is_cleaned_of_its_own_files_alone(tmp_path, wal):
    """Until a first base backup the archive is kept from growing for ever, by age - and that took every file of the folder and of those below."""
    said = _wal_cleaning(tmp_path, base_dir=tmp_path / "none")
    assert "no base backup yet" in said and _files(wal) == sorted(FILES_OF_OTHERS)


@needs_bash
def test_a_backup_folder_of_somebody_else_is_no_base_backup_of_this_archive(tmp_path, wal):
    """Its START WAL would be the line below which this archive is cut."""
    stranger = tmp_path / "base" / "20260105_before_rollback_FULL"
    stranger.mkdir(parents=True)
    (stranger / "backup_label").write_text("START WAL LOCATION: 0/9000028 (file 000000010000000000000009)\n", encoding="utf-8")
    said = _wal_cleaning(tmp_path, base_dir=tmp_path / "base")
    assert "asked:" not in said and "no base backup yet" in said


@needs_bash
def test_before_postgresql_17_only_postgresqls_own_history_files_go_with_the_cut(tmp_path, wal):
    """``pg_dump -Fc`` output is called ``<something>.backup`` as well. The cut compared the ninth letter on: a name too short to have one went."""
    own = tmp_path / "base" / "20260101T010000Z_FULL"
    own.mkdir(parents=True)
    (own / "backup_label").write_text("START WAL LOCATION: 0/9000028 (file 000000010000000000000009)\n", encoding="utf-8")

    said = _wal_cleaning(tmp_path, base_dir=tmp_path / "base")

    assert set(FILES_OF_OTHERS) <= set(_files(wal)) and "000000010000000000000002.00000028.backup" not in _files(wal)
    assert "backup_history_removed=1 backup_history_kept=0" in said, "a file of somebody else is not counted as one of them either"
    assert re.search(r"asked: \S+/wal 000000010000000000000009", said)
