"""A node that is replaced takes the configuration of the node that schedules - not the one it had.

Two nodes of a host keep a `data/` each (2.7.0.20). What a person changes while the estate runs - a backup
entry registered over MCP, a record edited on the console, a login stored - is written by the node that
schedules, into its own copy. A rolling deploy ends with the scheduler lease on the *other* node, so the
first one on the estate would have put an older configuration in force and told nobody: the entry
registered in the morning is not scheduled in the evening. Found on 2026-12-22, before the second node was
stood up on the worker.

The scripts are run here in a real bash, on two tool roots in a temporary folder, with a `docker` that only
writes down what it was asked: what matters is which files are where when the new container starts, and
that a copy that fails stopped nothing.

- happens: the holder's `config.json`, `data/`, `assets/` are in place before `upgrade-config` runs, what
  was deleted there is gone here, the node's own copy is in the way back, its own records are kept;
- must not happen: a node of another identity given files it cannot open; the running container stopped
  before the copy is safe; an edit made meanwhile left behind without a word;
- fails: the holder's folder cannot be read.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from dbabrain.control import deploy_code, node_config

BEFORE = "runtime/pre/docker-compose.yml.before"
KEY = base64.b64encode(b"k3y").decode() + "\n"


def _bash() -> str:
    found = (r"C:\Program Files\Git\bin\bash.exe" if os.name == "nt" else shutil.which("bash")) or ""
    if not found or not Path(found).exists():
        pytest.skip("no bash here: the scripts run on the worker's host, a Linux")
    return found


class Host:
    """Two tool roots, and a `docker` that logs its words and the files it finds when a command upgrades."""

    def __init__(self, tmp_path: Path, *, sealed: bool) -> None:
        self.tmp, self.sealed = tmp_path, sealed
        self.holder, self.node = tmp_path / "dbabrain", tmp_path / "dbabrain_b"
        self.suffix = ".age" if sealed else ""
        for root, who in ((self.holder, "holder"), (self.node, "node")):
            tree = self.tree(root)
            for name in ("config.json", "data/sql_targets.json", "assets/tasks/one.sql"):
                self.write(root, name, f"{who}'s {name}")
            if sealed:
                (tree / "sealed_tree.json").write_text('{"recipient": "age1one"}', encoding="utf-8")
            (root / "runtime" / "pre").mkdir(parents=True)
            (root / "docker-compose.yml").write_text("new file", encoding="utf-8")
            (root / BEFORE).write_text("file before", encoding="utf-8")
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.log = tmp_path / "docker.log"
        config = "sealed/data/sql_targets.json.age" if sealed else "data/sql_targets.json"
        (self.bin / "docker").write_bytes((
            "#!/bin/bash\ncat > /dev/null < /dev/stdin\n"
            f"echo \"$* [$(cat {config} 2>/dev/null)]\" >> '{self.log.as_posix()}'\n").encode())
        os.chmod(self.bin / "docker", 0o755)

    def tree(self, root: Path) -> Path:
        return root / "sealed" if self.sealed else root

    def path(self, root: Path, name: str) -> Path:
        return self.tree(root) / f"{name}{self.suffix}"

    def write(self, root: Path, name: str, text: str) -> None:
        path = self.path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def text(self, root: Path, name: str) -> str | None:
        path = self.path(root, name)
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def bash(self, script: str, *, stdin: str = "") -> subprocess.CompletedProcess:
        path = f"export PATH=\"$(cd '{self.bin.as_posix()}' && pwd):$PATH\"\n"
        return subprocess.run([_bash(), "-c", path + script], input=stdin, capture_output=True, text=True,
                              encoding="utf-8")

    def switch(self) -> subprocess.CompletedProcess:
        taking = node_config.Taking(self.holder.as_posix(), "runtime/pre", self.sealed)
        return self.bash(deploy_code.switch_script(self.node.as_posix(), "dbabrain", before_compose=BEFORE,
                                                   sealed=self.sealed, taking=taking), stdin=KEY)

    def asked(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def stopped(self) -> bool:
        return any(line.startswith("compose stop") for line in self.asked())

    def changed(self) -> list[str]:
        done = self.bash(node_config.changed_since_script(self.holder.as_posix(), self.node.as_posix()))
        assert done.returncode == 0, done.stderr
        return done.stdout.split()


@pytest.fixture(params=[True, False], ids=["sealed", "clear"])
def host(request, tmp_path):
    return Host(tmp_path, sealed=request.param)


# --------------------------------------------------------------------------- #
# happens
# --------------------------------------------------------------------------- #
def test_what_is_upgraded_and_started_is_the_configuration_of_the_node_that_schedules(host):
    done = host.switch()

    assert done.returncode == 0, done.stdout + done.stderr
    asked = host.asked()
    upgrade = next(line for line in asked if "upgrade-config" in line and "dry_run" in line)
    assert "[holder's data/sql_targets.json]" in upgrade, "upgraded in the new image as the holder had it"
    assert "[holder's data/sql_targets.json]" in next(line for line in asked if line.startswith("compose up -d"))
    for name in ("config.json", "data/sql_targets.json", "assets/tasks/one.sql"):
        assert host.text(host.node, name) == f"holder's {name}"
        assert host.text(host.holder, name) == f"holder's {name}", "the holder's own files are only read"


def test_what_was_added_or_deleted_on_the_holder_is_so_here_too(host):
    host.write(host.holder, "data/ssh_keys/new_key", "registered over MCP this morning")
    host.write(host.node, "data/retired.json", "deleted on the holder since")

    assert host.switch().returncode == 0

    assert host.text(host.node, "data/ssh_keys/new_key") == "registered over MCP this morning"
    assert host.text(host.node, "data/retired.json") is None


def test_a_holder_with_no_sql_of_its_own_is_a_state_not_a_failure(host):
    """`assets/` is the operator's own SQL and scripts; a node with none has no such folder. The first
    rehearsal on two real containers was refused for it (2026-12-22)."""
    shutil.rmtree(host.tree(host.holder) / "assets")

    done = host.switch()

    assert done.returncode == 0, done.stdout + done.stderr
    assert host.text(host.node, "data/sql_targets.json") == "holder's data/sql_targets.json"
    assert not (host.tree(host.node) / "assets").exists(), "deleted there is deleted here - and kept in the way back"
    assert (host.node / "runtime" / "pre" / "own" / "assets").is_dir()
    assert host.changed() == []


def test_the_nodes_own_files_are_moved_to_the_way_back_not_deleted(host):
    assert host.switch().returncode == 0

    own = host.node / "runtime" / "pre" / "own"
    kept = sorted(path.relative_to(own).as_posix() for path in own.rglob("*") if path.is_file())
    assert kept == sorted(f"{name}{host.suffix}" for name in
                          ("config.json", "data/sql_targets.json", "assets/tasks/one.sql"))
    assert (own / f"data/sql_targets.json{host.suffix}").read_text(encoding="utf-8") == "node's data/sql_targets.json"


def test_a_sealed_nodes_records_are_added_to_never_replaced(tmp_path):
    """Evidence and instance bundles are written by whichever node ran the work: each may hold one the other
    never had, and a record is not configuration."""
    host = Host(tmp_path, sealed=True)
    host.write(host.holder, "runtime/evidence/facts/of_the_holder.json", "h")
    host.write(host.node, "runtime/evidence/facts/of_this_node.json", "n")

    assert host.switch().returncode == 0

    assert host.text(host.node, "runtime/evidence/facts/of_the_holder.json") == "h"
    assert host.text(host.node, "runtime/evidence/facts/of_this_node.json") == "n"


def test_without_another_node_that_schedules_the_node_keeps_its_own(host):
    script = deploy_code.switch_script(host.node.as_posix(), "dbabrain", before_compose=BEFORE, sealed=host.sealed)

    assert host.bash(script, stdin=KEY).returncode == 0

    assert host.text(host.node, "data/sql_targets.json") == "node's data/sql_targets.json"


# --------------------------------------------------------------------------- #
# must not happen, and fails
# --------------------------------------------------------------------------- #
def _nothing_was_stopped(host, done, why):
    assert done.returncode == 5, done.stdout + done.stderr
    assert "REFUSED" in done.stdout and why in done.stdout
    assert not host.stopped(), host.asked()
    assert (host.node / "docker-compose.yml").read_text(encoding="utf-8") == "file before"
    assert host.text(host.node, "data/sql_targets.json") == "node's data/sql_targets.json"


def test_two_sealed_trees_of_two_identities_are_refused_before_anything_stops(tmp_path):
    host = Host(tmp_path, sealed=True)
    (host.holder / "sealed" / "sealed_tree.json").write_text('{"recipient": "age1other"}', encoding="utf-8")

    _nothing_was_stopped(host, host.switch(), "are not one identity")


def test_a_sealed_node_beside_a_clear_one_is_refused_either_way_round(tmp_path):
    sealed = Host(tmp_path / "s", sealed=True)
    (sealed.holder / "sealed" / "sealed_tree.json").unlink()
    _nothing_was_stopped(sealed, sealed.switch(), "are not one identity")

    clear = Host(tmp_path / "c", sealed=False)
    (clear.holder / "sealed").mkdir()
    _nothing_was_stopped(clear, clear.switch(), "keeps its files sealed and this node keeps them clear")


def test_a_configuration_that_cannot_be_copied_stops_nothing(host):
    host.path(host.holder, "config.json").unlink()

    _nothing_was_stopped(host, host.switch(), "could not be copied")


# --------------------------------------------------------------------------- #
# what the holder changed after it was taken
# --------------------------------------------------------------------------- #
def test_a_file_the_holder_changed_after_it_was_taken_is_named(host):
    assert host.switch().returncode == 0
    assert host.changed() == []

    later = time.time() + 5
    for name in ("data/sql_targets.json", "assets/tasks/__pycache__/one.pyc", "data/.writing.tmp"):
        host.write(host.holder, name, "edited meanwhile")
        os.utime(host.path(host.holder, name), (later, later))

    assert host.changed() == [f"data/sql_targets.json{host.suffix}"], "a cache and a half-written file are not configuration"


def test_a_node_that_never_took_any_has_no_moment_to_compare_with(host):
    assert host.changed() == []
