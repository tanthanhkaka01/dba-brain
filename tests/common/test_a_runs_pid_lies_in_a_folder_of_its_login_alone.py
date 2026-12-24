"""A run's pid file is written to, and read from, a folder that is this login's and nobody else's.

A backup writes its pid to `/tmp/dbabrain_runs/<tag>.pid`, and `backup-stop` ends the process tree of the pid it reads there.
Whoever made that folder first owned it, and a tag is the entry's name and the next run number: a link of theirs under it
was written through - a file of the login overwritten by a number - and a number of theirs was the process that was ended.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dbabrain.lib import script_receipt

SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts"
DRIVERS = sorted(path for path in SCRIPTS.glob("*/*.sh") if path.parent.name != "stop")
BASH = shutil.which("bash")
TAG = "ACME_FULL_7"

pytestmark = pytest.mark.skipif(BASH is None, reason="no bash on this machine")


def _bash(text: str, root: Path, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, "-c", text], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "TMPDIR": root.as_posix(), "DBABRAIN_RUN_TAG": TAG, **env})


def _writes_its_pid(script: Path) -> str:
    """The script's own lines, from its tag to the folder's warning, cut out of the shipped file."""
    text = script.read_text(encoding="utf-8")
    block = text[text.index('if [ -n "${DBABRAIN_RUN_TAG:-}" ]; then\n'):]
    return "set -u\n" + block[:block.index("\nfi\n") + 4]


@pytest.mark.parametrize("script", DRIVERS, ids=lambda path: path.name)
def test_a_run_leaves_its_pid_in_a_folder_only_its_login_opens(tmp_path, script):
    done = _bash(_writes_its_pid(script) + 'echo "$$ $(cat "$run_file") $(stat -c %a "$run_dir")"', tmp_path)

    own, kept, mode = done.stdout.split()
    assert done.returncode == 0 and not done.stderr and own == kept, done.stdout + done.stderr
    assert mode == "700" or sys.platform == "win32"
    assert (tmp_path / "dbabrain_runs").is_dir() and not list((tmp_path / "dbabrain_runs").iterdir()), "removed on exit"


@pytest.mark.skipif(sys.platform == "win32", reason="modes are a POSIX host's")
@pytest.mark.parametrize("script", DRIVERS, ids=lambda path: path.name)
def test_a_folder_an_earlier_version_left_open_is_closed_and_a_link_in_it_is_not_written_through(tmp_path, script):
    runs = tmp_path / "dbabrain_runs"
    runs.mkdir(mode=0o775)
    runs.chmod(0o775)
    (tmp_path / "keep").write_text("mine")
    (runs / f"{TAG}.pid").symlink_to(tmp_path / "keep")
    done = _bash(_writes_its_pid(script) + 'stat -c %a "$run_dir"', tmp_path)

    assert done.stdout.strip() == "700" and (tmp_path / "keep").read_text() == "mine", done.stderr


#: `[ -O folder ]` answering as it does for another login's folder: one suite has one login.
ANOTHER_LOGINS = '[() { if [[ "$1" == -O ]]; then return 1; fi; builtin [ "$@"; }\n'


def _taken(root: Path, by: str) -> str:
    """The folder's name taken by a file, or by a folder of another login that names a process; what the shell needs."""
    if by == "a file":
        (root / "dbabrain_runs").write_text("somebody else's")
        return ""
    (root / "dbabrain_runs").mkdir()
    (root / "dbabrain_runs" / f"{TAG}.pid").write_text("4242")
    return ANOTHER_LOGINS


TAKEN = pytest.mark.parametrize("by", ["a file", "another login's folder"])


@TAKEN
@pytest.mark.parametrize("script", DRIVERS, ids=lambda path: path.name)
def test_a_name_somebody_else_took_is_not_written_to_and_the_backup_goes_on(tmp_path, script, by):
    done = _bash(_taken(tmp_path, by) + _writes_its_pid(script) + "echo goes on", tmp_path)

    assert done.returncode == 0 and "goes on" in done.stdout
    assert "is not a folder of this login alone" in done.stderr and "backup-stop cannot end it" in done.stderr
    held = tmp_path / "dbabrain_runs"
    assert (held if by == "a file" else held / f"{TAG}.pid").read_text() in ("somebody else's", "4242")


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link needs a right on Windows")
def test_neither_is_a_link_to_a_folder_of_ours(tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "dbabrain_runs").symlink_to(tmp_path / "home")
    done = _bash(_writes_its_pid(DRIVERS[0]), tmp_path)

    assert "is not a folder of this login alone" in done.stderr and not list((tmp_path / "home").iterdir())


def _stop(root: Path, before: str = "") -> subprocess.CompletedProcess:
    return _bash(before + (SCRIPTS / "stop" / "backup_stop.sh").read_text(encoding="utf-8"), root, DB_TYPE="postgresql")


@TAKEN
def test_a_stop_ends_no_process_somebody_else_names_and_does_not_say_it_is_done(tmp_path, by):
    done = _stop(tmp_path, _taken(tmp_path, by))

    assert done.returncode != 0 and not script_receipt.ended_ok(done.stdout)
    assert "the run's own process was not looked for" in script_receipt.error_reason(done.stderr)
    assert [step["step"] for step in script_receipt.read(done.stdout, where="t")["stop_steps"]] == ["pid_file"]


@pytest.mark.parametrize("folder", [False, True])
def test_a_stop_with_no_pid_of_that_run_says_so_as_before(tmp_path, folder):
    if folder:
        (tmp_path / "dbabrain_runs").mkdir(mode=0o700)
    done = _stop(tmp_path)

    assert done.returncode == 0 and script_receipt.ended_ok(done.stdout), done.stderr
