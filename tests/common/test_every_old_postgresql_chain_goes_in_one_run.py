"""Every PostgreSQL backup chain past its window goes in one run, whole - and nothing inside the window with it.

The function that removes a chain used the variable of the loop that calls it: a function of ``sh`` shares its caller's names.
The chain after a removed one then began with a folder that was already gone, its own FULL was in no chain, and at most one old
chain went in a run - of four that were due, one went whole and the others left folders behind.

The script's own sweep runs here, in a real shell, on made-up folders.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dbabrain import common

SCRIPT = Path(common.__file__).parent / "backup_scripts" / "postgresql" / "pg_basebackup_database.sh"
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = str(GIT_BASH) if GIT_BASH.is_file() else shutil.which("bash")
pytestmark = pytest.mark.skipif(not BASH, reason="the sweep is shell")

NOW = datetime.now(timezone.utc)


def _name(days: float, kind: str) -> str:
    return f"{NOW - timedelta(days=days):%Y%m%dT%H%M%SZ}_{kind}"


def _sweep(tmp_path: Path, names: list[str], *, window: str = "7 days ago", sweep: str = "1") -> tuple[list[str], str]:
    """The script's retention, cut out of it as it stands, over ``names``: what is left, and what it said."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("cleanup=$(cat <<CLEANUP")
    part = text[start:text.index("\nfi\n", start) + 4]
    base = tmp_path / "base"
    for name in names:
        (base / name).mkdir(parents=True)
        (base / name / "base.tar.zst").write_bytes(b"x")
    folder = base.as_posix()
    folder = f"/{folder[0].lower()}{folder[2:]}" if os.name == "nt" else folder
    run = tmp_path / "sweep.sh"
    own = next(line for line in text.splitlines() if line.startswith("own_base="))
    run.write_text(f"run_db() {{ sh -c \"$1\"; }}\nbase_dir='{folder}'\n{own}\nretention_window='{window}'\nsweep_bases='{sweep}'\n{part}",
                   encoding="utf-8", newline="\n")
    done = subprocess.run([BASH, run.as_posix()], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and not done.stderr, done.stderr
    return sorted(path.name for path in base.iterdir()), done.stdout


def _chain(days: float, incrementals: int) -> list[str]:
    return [_name(days, "FULL"), *(_name(days - 0.1 * (n + 1), "INCR") for n in range(incrementals))]


def test_four_old_chains_go_whole_in_one_run_and_the_one_in_the_window_stays(tmp_path):
    old = [name for days, incrementals in ((40, 2), (30, 0), (20, 3), (10, 1)) for name in _chain(days, incrementals)]
    kept = _chain(2, 2)
    left, said = _sweep(tmp_path, old + kept)
    assert left == sorted(kept)
    assert said.count("retention: removing") == len(old), "each folder once, and none that is gone already"


def test_a_chain_whose_last_incremental_is_in_the_window_stays_whole_after_older_ones_went(tmp_path):
    """Its FULL is past the window, and every incremental in the window needs it."""
    kept = [_name(9, "FULL"), _name(8, "INCR"), _name(3, "INCR")]
    left, _said = _sweep(tmp_path, _chain(30, 1) + _chain(20, 0) + kept)
    assert left == sorted(kept)


def test_nothing_past_the_window_and_nothing_goes(tmp_path):
    kept = _chain(6, 2) + _chain(1, 0)
    left, said = _sweep(tmp_path, kept)
    assert left == sorted(kept) and "removing" not in said


def test_keep_sweeps_nothing(tmp_path):
    old = _chain(40, 1) + _chain(30, 1)
    left, said = _sweep(tmp_path, old, sweep="")
    assert left == sorted(old) and "base chains kept (keep)" in said
