"""The container image carries dbabrain's bytecode, so a process it starts compiles nothing.

Why it matters: the image tells Python to write no bytecode, and nothing else wrote it either. Every process compiled
every module it imported before it did anything - 200 ms of CPU for `metrics collect`, 490 for the backup workflow - and
the scheduler starts some two hundred a minute: over half a CPU of the worker, for work whose result was thrown away
each time. Nothing failed and nothing was logged, so nothing said so.

The Dockerfile's own command is run here, on a copy of the package, and what a process then loads is read from Python.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
COMPILES = re.compile(r"^RUN python (-m compileall .+)$", re.MULTILINE)
#: As a container of the image runs: it writes no bytecode of its own.
AS_THE_IMAGE = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    """The tool root of the image: a copy of the package's ``lib``, after the Dockerfile's command."""
    root = tmp_path_factory.mktemp("image")
    (root / "dbabrain").mkdir()
    shutil.copy2(ROOT / "dbabrain" / "__init__.py", root / "dbabrain")
    shutil.copytree(ROOT / "dbabrain" / "lib", root / "dbabrain" / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    before = _loaded(root)
    assert before["compiled"] and not before["bytecode"], "the copy starts with none, as a build does"
    subprocess.run([sys.executable, *shlex.split(COMPILES.search(DOCKERFILE).group(1))], cwd=root, env=AS_THE_IMAGE,
                   check=True, timeout=300)
    return root


def _loaded(root: Path) -> dict[str, list[str]]:
    """The modules of dbabrain one process loads there, by where Python says their code came from."""
    said = subprocess.run([sys.executable, "-v", "-c", "import dbabrain.lib.config, dbabrain.lib.models"], cwd=root,
                          env=AS_THE_IMAGE, capture_output=True, text=True, timeout=300, check=True).stderr
    package = (root / "dbabrain").as_posix()
    code = [line for line in (line.replace("\\\\", "/").replace("\\", "/") for line in said.splitlines())
            if line.startswith("# code object from ") and package in line]
    return {"bytecode": [line for line in code if ".pyc" in line], "compiled": [line for line in code if ".pyc" not in line]}


def test_a_process_of_the_image_loads_every_module_from_bytecode(image):
    loaded = _loaded(image)

    assert loaded["compiled"] == []
    assert len(loaded["bytecode"]) > 5


def test_a_file_changed_after_the_build_is_what_runs(image):
    """A hotfix copied into a container: its bytecode is of another file, and is not used."""
    version = image / "dbabrain" / "lib" / "version.py"
    version.write_text('__version__ = "0.0.0-changed"\n', encoding="utf-8")

    said = subprocess.run([sys.executable, "-c", "from dbabrain.lib.version import __version__; print(__version__)"],
                          cwd=image, env=AS_THE_IMAGE, capture_output=True, text=True, timeout=300, check=True).stdout

    assert said.strip() == "0.0.0-changed"


def test_the_package_is_compiled_where_it_is_run_and_after_it_was_installed():
    """Installed first: `pip install .` packages the folder as it finds it. Compiled as root, before the image's user."""
    order = [DOCKERFILE.index(step) for step in ("\nCOPY dbabrain ./dbabrain\n", "\nRUN pip install --no-deps .",
                                                 COMPILES.search(DOCKERFILE).group(0), "\nUSER dbabrain\n")]

    assert order == sorted(order)
    assert COMPILES.search(DOCKERFILE).group(1).split()[-1] == "dbabrain"
