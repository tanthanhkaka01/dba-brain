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
                                                  "when_it_stops=unless-stopped, memory_limit_mb=none, ports=5433->5432/tcp, runs_as=root")
    app = rows["container:app"]["message"]
    assert "restarts=14" in app and "memory_limit_mb=512" in app and "health=none stated" in app and "exit_code=1" in app
    assert "started=never" in rows["container:never"]["message"] and "when_it_stops=no" in rows["container:never"]["message"]


def _held(name, user="", privileged="false", pid="", rights="", folders="", network="bridge", devices="", guards=""):
    return f"/{name}|x|running||2026-12-26T06:59:27Z|0|no|0|0||{network}|{user}|{privileged}|{pid}|{rights}|{folders}|{devices}|{guards}|0"


def _said(rows, name):
    return dict(part.split("=", 1) for part in rows[f"container:{name}"]["message"].split(", "))


@pytest.mark.parametrize("folder", ["/root/.ssh", "/etc/cron.d", "/etc/systemd/system", "/usr/local/bin", "/home", "/home/root/.ssh", "/var/lib/docker/volumes"])
def test_a_folder_inside_the_hosts_system_counts_where_it_may_be_written(tmp_path, folder):
    """Whole folders alone were compared: /root was told, a writable /root/.ssh was not."""
    said = _said(_run(tmp_path, ENGINE_OUTPUT=_held("one", folders=f"/srv/data {folder} ")), "one")
    assert said["on_the_host"] == "root" and (folder in said["through"] or "the home of root" in said["through"])


@pytest.mark.parametrize("folder", ["/etc/cron.d:ro", "/etc/localtime", "/var/lib/docker/volumes/shop/_data", "/home/nobody-here/app", "/var/log/shop"])
def test_a_folder_that_makes_nobody_root_is_not_told(tmp_path, folder):
    assert "on_the_host" not in _said(_run(tmp_path, ENGINE_OUTPUT=_held("one", folders=f"{folder} ")), "one")


def test_a_disk_of_the_host_is_told_and_a_guard_that_is_off_is_said(tmp_path):
    rows = _run(tmp_path, ENGINE_OUTPUT="\n".join([_held("disk", devices="/dev/sda /dev/dri/card0 "), _held("bare", guards="apparmor=unconfined seccomp=unconfined ")]))
    assert _said(rows, "disk")["through"] == "the host's device /dev/sda"
    assert _said(rows, "bare")["guards_off"] == "AppArmor seccomp" and "on_the_host" not in _said(rows, "bare")


def test_who_the_first_process_is_stands_beside_the_account_of_the_image():
    """A PostgreSQL's image names root and its entry point gives it up: 27 processes of uid 999 were told as root."""
    code = SCRIPT.read_text(encoding="utf-8")
    assert 'is=$(stat -c %u "/proc/$process" 2>/dev/null)' in code and 'account="uid $is (its image: root)"' in code


def test_a_container_in_which_root_is_root_on_the_host_says_so_and_through_what(tmp_path):
    """Two containers held the engine's socket of their host and the page named their image, their state and their ports."""
    rows = _run(tmp_path, ENGINE_OUTPUT="\n".join([
        _held("socket", folders="/srv/data /var/run/docker.sock:ro "), _held("all", privileged="true"), _held("trace", pid="host", rights="CAP_SYS_PTRACE "),
        _held("etc", folders="/etc "), _held("somebody", user="1000:1000", folders="/var/run/docker.sock "),
        _held("reads", pid="host", network="host", folders="/:ro /etc:ro "), _held("time", rights="CAP_SYS_TIME "), _held("plain", folders="/srv/data ")]))
    said = {name: dict(part.split("=", 1) for part in rows[f"container:{name}"]["message"].split(", ")) for name in
            ("socket", "all", "trace", "etc", "somebody", "reads", "time", "plain")}
    assert {name: (one.get("on_the_host"), one.get("through")) for name, one in said.items() if one.get("through")} == {
        "socket": ("root", "the engine's socket"), "all": ("root", "privileged"), "trace": ("root", "the capability SYS_PTRACE over the host's processes"),
        "etc": ("root", "the host's folder /etc"), "somebody": ("not by its account", "the engine's socket")}
    assert said["reads"]["shares"] == "network processes" and said["time"]["capabilities"] == "SYS_TIME" and said["somebody"]["runs_as"] == "1000:1000"


def test_an_engine_that_runs_apart_makes_nobody_root_on_the_host(tmp_path):
    rows = _run(tmp_path, ENGINE_OUTPUT=_held("all", privileged="true"), ENGINE_SECURITY="[name=seccomp,profile=builtin name=rootless]")
    assert "on_the_host" not in rows["container:all"]["message"]


def test_the_environment_of_a_container_is_never_asked_for():
    """It holds passwords."""
    code = "\n".join(line for line in SCRIPT.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
    assert ".Config.Env" not in code and " env" not in code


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
