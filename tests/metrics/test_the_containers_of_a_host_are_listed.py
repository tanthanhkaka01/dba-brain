"""Every container of a Linux host is listed, running or not, with what it takes to know it again.

Ten containers ran on the worker's host, the node that builds the page and its store among them, and the page of that host
named none of them (2026-12-26). The script is run whole, on what Docker's ``inspect`` answered there.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "os" / "linux" / "036_os_container_inventory.sh")
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

INSPECT = """/store|postgres:18.7|running|healthy|2026-12-26T06:59:27.123456789Z|0|unless-stopped|0|0|5433->5432/tcp 5433->5432/tcp
/app|registry.example/app:2|restarting||2026-12-26T07:01:02Z|14|always|536870912|1|
/old|busybox|exited||2026-11-02T01:00:00Z|0|no|0|137|
/never|busybox|created||0001-01-01T00:00:00Z|0||0|0|"""


def _run(tmp_path, **env):
    inherited = {k: v for k, v in os.environ.items() if k != "ENGINE_OUTPUT"}
    done = subprocess.run([BASH, SCRIPT.as_posix()], capture_output=True, text=True, timeout=60, cwd=tmp_path, env={**inherited, **env})
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def _engine(tmp_path, body):
    """A made-up ``docker`` first on the path, and a ``sudo`` that refuses: the script asks again through it, and where the
    machine's own sudo takes no password (GitHub's) the real Docker answered in place of this one."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name, text in (("docker", body), ("sudo", "exit 1\n")):
        (folder / name).write_bytes(b"#!/bin/bash\n" + text.encode())
        (folder / name).chmod(0o755)
    return {"PATH": str(folder) + os.pathsep + os.environ.get("PATH", "")}


def test_every_container_is_a_row_running_or_not_and_the_count_says_of_how_many(tmp_path):
    rows = _run(tmp_path, ENGINE_OUTPUT=INSPECT)
    assert {item: row["metric_value"] for item, row in rows.items() if item.startswith("container:")} == {
        "container:store": "running", "container:app": "restarting", "container:old": "exited", "container:never": "created"}
    assert (rows["containers"]["metric_value"], rows["containers"]["metric_unit"]) == ("1", "summary") and "of=4" in rows["containers"]["message"]
    assert {row["status"] for row in rows.values()} == {"LOGGING"}


def test_a_row_says_what_it_takes_to_know_the_container_again(tmp_path):
    rows = _run(tmp_path, ENGINE_OUTPUT=INSPECT)
    assert rows["container:store"]["message"] == ("name=store, image=postgres:18.7, health=healthy, started=2026-12-26T06:59:27Z, restarts=0, "
                                                  "when_it_stops=unless-stopped, memory_limit_mb=none, ports=5433->5432/tcp")
    app = rows["container:app"]["message"]
    assert "restarts=14" in app and "memory_limit_mb=512" in app and "health=none stated" in app and "exit_code=1" in app
    assert "started=never" in rows["container:never"]["message"] and "when_it_stops=no" in rows["container:never"]["message"]


def test_a_host_where_docker_answers_nobody_says_so_and_lists_none(tmp_path):
    rows = _run(tmp_path, **_engine(tmp_path, "echo 'permission denied' >&2; exit 1\n"))
    assert rows["container"]["metric_unit"] == "unreadable" and "does not answer" in rows["container"]["message"]
    assert rows["containers"]["metric_value"] == "unknown", "not 0: nobody counted"


def test_a_host_with_docker_and_no_container_has_none(tmp_path):
    rows = _run(tmp_path, **_engine(tmp_path, "exit 0\n"))
    assert list(rows) == ["containers"] and rows["containers"]["metric_value"] == "0"


def test_a_container_that_ends_while_it_is_read_costs_the_others_nothing(tmp_path):
    body = "case $1 in ps) echo a; echo b ;; inspect) echo '/a|busybox|running||2026-12-26T07:00:00Z|0|no|0|0|'; echo 'no such object: b' >&2; exit 1 ;; esac\n"
    rows = _run(tmp_path, **_engine(tmp_path, body))
    assert set(rows) == {"container:a", "containers"} and "of=1" in rows["containers"]["message"]


def test_the_script_changes_nothing_and_has_unix_line_endings():
    text = SCRIPT.read_bytes()
    assert b"\r\n" not in text
    code = "\n".join(line for line in text.decode().splitlines() if not line.lstrip().startswith("#"))
    assert not [word for word in (" rm ", " stop ", " restart ", " start ", " exec ", " kill ", " prune") if word in code]
