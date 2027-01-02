"""An archived WAL segment that is empty or cut off is damaged from the run that lists it.

Why it matters: on 2026-12-26 the host of the store hung. The archive_command had answered for a segment the disk did not hold yet,
and the file was 0 bytes when the host was up again. PostgreSQL counted it as archived; its copy on the repository had the same
checksum, that of nothing, and so *match*; the catalog said ``ok`` and ``verified``. Every backup before it restored to there and
no further, and the first to say so was a person who read the calendar four days later.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.lib import chain_coordinates, integrity

SCRIPT = Path(integrity.__file__).resolve().parents[1] / "common" / "backup_scripts" / "postgresql" / "pg_archive_wal.sh"
BASH = shutil.which("bash")
MIB = 1024 * 1024
A, B, C = (f"0000000100000134000000{tail}" for tail in ("5F", "60", "61"))


def _listed(tmp_path, sizes: dict[str, int], segment: str = "1MB") -> dict[str, dict]:
    """The script's own receipt of an archive made of ``sizes``, read as the catalog reads it."""
    if BASH is None:
        pytest.skip("needs bash")
    wal = tmp_path / "wal"
    wal.mkdir()
    for name, size in sizes.items():
        (wal / name).write_bytes(b"\x01" * size)
    text = SCRIPT.read_text(encoding="utf-8")
    helpers = text[text.index("json_text() {"):text.index("die() {")]
    block = text[text.index("# The file's path on this server, not inside the container (0.34.0)"):text.index("# --- 3.")]
    script = "\n".join(['die() { echo "DIE $1"; exit 1; }',
                        f"run_db() {{ case \"$1\" in *wal_segment_size*) echo '{segment}' ;; *) bash -c \"$1\" </dev/null ;; esac; }}",
                        helpers, f"wal_dir='{wal.as_posix()}'", "container=''", "CATALOG_AFTER=", "CATALOG_MAX_FILES=200", block])
    done = subprocess.run([BASH, "-s"], input=script.encode(), capture_output=True, timeout=60)
    return {item["file_name"]: item for item in integrity.parse_file_lines(done.stdout.decode())}


def test_an_empty_segment_and_one_cut_off_are_damaged_and_the_whole_ones_are_not(tmp_path):
    files = _listed(tmp_path, {A: MIB, B: 0, C: MIB // 2, f"{A}.00000028.backup": 300})

    assert {
        name.upper(): integrity.file_verdict(item) for name, item in files.items()} == {
        A: "ok", B: "verify_failed", C: "verify_failed", f"{A}.00000028.BACKUP": "ok"}, "a history file is small by right"
    assert "0 bytes, and a whole WAL segment of this cluster is 1048576" in files[B]["engine_verify_text"]


def test_what_a_damaged_segment_breaks_is_known_by_its_place_in_the_log(tmp_path):
    """Without it the alert said that what the loss breaks *is not known*."""
    files = _listed(tmp_path, {A: MIB, B: 0, C: MIB})

    assert files[A]["chain_last"] == files[B]["chain_first"] and files[B]["chain_last"] == files[C]["chain_first"]
    assert {files[name]["chain_timeline"] for name in (A, B, C)} == {"1"}


def test_the_size_is_the_clusters_own_and_a_cluster_that_does_not_say_it_judges_nothing(tmp_path):
    (tmp_path / "said").mkdir()
    (tmp_path / "silent").mkdir()
    assert integrity.file_verdict(_listed(tmp_path / "said", {A: MIB}, segment="16MB")[A]) == "verify_failed", "1 MB of 16"
    assert integrity.file_verdict(_listed(tmp_path / "silent", {A: MIB}, segment="")[A]) == "ok"


def test_the_receipt_says_when_a_segment_was_archived(tmp_path):
    stamp = _listed(tmp_path, {A: MIB})[A]["mtime_utc"]
    assert stamp and len(stamp) == 20 and stamp.endswith("Z")


@pytest.mark.parametrize("name, size, kind, damaged", [
    (B, 0, "WAL", True), (B, 5_000_000, "WAL", True), (B, 16 * MIB, "WAL", False), (B, 32 * MIB, "WAL", False), (B, 64 * MIB, "WAL", True), (B, None, "WAL", False),
    ("00000002.history", 40, "WAL", False), (f"{B}.partial", 0, "WAL", False), ("APP_LOG.trn", 0, "LOG", False)])
def test_every_way_into_the_catalog_refuses_a_size_no_cluster_has(name, size, kind, damaged):
    """The backfill of a folder and a run that died are read without the script's word. A cluster of 64 MB segments has 64 of them
    to a log file, so none is called ...60."""
    assert bool(integrity.wal_not_whole(name, size, kind)) == damaged
    if damaged:
        assert not chain_coordinates.postgresql_wal(name, size)
