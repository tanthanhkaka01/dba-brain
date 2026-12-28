"""Report pages and archived logs are sealed where they are on a sealed worker (2.0.0, 1.500, plan S7).

S6 sealed the configuration, the secrets and the operator's scripts into memory; read an hour after, the
worker's disk still held 20 GB of report pages and 73 GB of logs in clear - server names, database names,
sizes, error texts. No tmpfs holds that, so the operator chose (2026-12-02): **every report file sealed,
the past days of every log sealed, today's live log clear**, and task outputs on a tmpfs. The pages must
still be served, the inventory still read and rewritten, the assistant still able to read an old log -
so a file sealed in place keeps its name and place, and every reader opens it through one opener:

- what is in scope: every file under ``runtime/reports/`` and every ``logs/<name>_YYYYMMDD.log``, never
  the live log or a writer's temp file;
- a file sealed in place opens to its bytes, keeps its mode and mtime (pages are told apart by mtime),
  and is never sealed twice; a clear file reads as it is, with no identity anywhere;
- the daemon's pass seals what was still for 2 s, leaves a file still being written, and stops a pass
  at its budget so a backlog never holds the loop;
- the web host serves a sealed page opened, and the assistant reads a sealed log;
- ``sealed-file seal-in-place`` (the migration) is resumable and needs only the public keys;
- a worker sealed before this version gets the ``runtime/output`` tmpfs from ``deploy-code``;
- a busy broker socket is asked again, not failed (S8).
"""

from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("pyrage")

from dbabrain.common import cli as common_cli  # noqa: E402
from dbabrain.common import sealed_file  # noqa: E402
from dbabrain.control.deploy_code import plan_compose  # noqa: E402
from dbabrain.jobs import sealed_node  # noqa: E402
from dbabrain.lib import process_liveness, secret_broker  # noqa: E402
from dbabrain.lib import sealed_tree as T  # noqa: E402
from conftest import worker_compose  # noqa: E402
from dbabrain.lib.secret_text import encrypt_secret_text  # noqa: E402
from dbabrain.lib.vault_file import new_identity  # noqa: E402
from dbabrain.webhost.server import make_handler  # noqa: E402

PASSPHRASE = "a passphrase for this test only"


@pytest.fixture
def node(tmp_path, monkeypatch):
    """A sealed tool root: a tree whose identity is in its store, and that identity held by this process."""
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text(
        json.dumps(encrypt_secret_text({"OTHER": "x"}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    _id, recovery = new_identity()
    sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                    data_dir=root / "data", store_key=PASSPHRASE)
    manifest = T.load_manifest(root / T.TREE_DIR)
    from dbabrain.lib.secret_text import load_secret_text

    identity = load_secret_text(root / "data", key=PASSPHRASE)[manifest.identity_ref]
    monkeypatch.setattr(T, "_NODE_IDENTITY", [identity])
    (root / "runtime" / "reports").mkdir(parents=True)
    (root / "logs").mkdir()
    return {"root": root, "recipients": manifest.recipients, "identity": identity}


def _old(path: Path, seconds: float = 60) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_the_reports_and_the_archived_days_are_in_scope_and_nothing_else():
    assert T.in_place_scope("runtime/reports/server-metrics.html")
    assert T.in_place_scope("runtime/reports/sqlserver/20261202_index-usage.json")
    assert T.in_place_scope("logs/jobs_20261201.log")
    assert not T.in_place_scope("logs/jobs.log")
    assert not T.in_place_scope("runtime/reports/.server-metrics.html.tmp")
    assert not T.in_place_scope("logs/archive/jobs_20261201.log")
    assert not T.in_place_scope("data/sql_commands.json")
    assert not T.in_place_scope("runtime/output/sql_tasks/result.xlsx")


def test_a_sealed_page_opens_to_its_bytes_and_keeps_its_name_mode_and_mtime(node):
    page = node["root"] / "runtime" / "reports" / "server-metrics.html"
    page.write_bytes(b"<html>MSSQL25 tempdb 80%</html>")
    _old(page, 3600)
    mtime = page.stat().st_mtime_ns
    assert T.seal_in_place(page, relative="runtime/reports/server-metrics.html", recipients=node["recipients"])
    assert T.file_is_sealed(page)
    assert b"MSSQL25" not in page.read_bytes()
    assert page.stat().st_mtime_ns == mtime
    assert T.read_opened(page) == b"<html>MSSQL25 tempdb 80%</html>"
    assert not T.seal_in_place(page, relative="runtime/reports/server-metrics.html", recipients=node["recipients"])
    assert T.read_opened(page) == b"<html>MSSQL25 tempdb 80%</html>"


def test_a_copy_of_a_sealed_page_under_its_dated_name_opens_too(node):
    page = node["root"] / "runtime" / "reports" / "sla.html"
    page.write_bytes(b"SLA")
    T.seal_in_place(page, relative="runtime/reports/sla.html", recipients=node["recipients"])
    copy = page.with_name("20261202_sla.html")
    copy.write_bytes(page.read_bytes())
    assert T.read_opened(copy) == b"SLA"


def test_a_clear_file_reads_as_it_is_with_no_identity_anywhere(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "_NODE_IDENTITY", [])
    monkeypatch.delenv(T.SEALED_TREE_ENV_VAR, raising=False)
    page = tmp_path / "page.html"
    page.write_bytes(b"clear")
    assert T.read_opened(page) == b"clear"


def test_the_pass_seals_what_is_still_and_leaves_the_live_log_and_a_file_being_written(node):
    root = node["root"]
    still = root / "runtime" / "reports" / "a.html"
    still.write_bytes(b"A")
    _old(still)
    young = root / "runtime" / "reports" / "b.html"
    young.write_bytes(b"B")
    archived = root / "logs" / "jobs_20261201.log"
    archived.write_bytes(b"yesterday")
    _old(archived)
    live = root / "logs" / "jobs.log"
    live.write_bytes(b"today")
    _old(live)

    sealer = sealed_node.InPlaceSealer(root, recipients=node["recipients"])
    found = sealer.run(force=True)
    assert sorted(found["sealed"]) == ["logs/jobs_20261201.log", "runtime/reports/a.html"]
    assert not T.file_is_sealed(young) and not T.file_is_sealed(live)
    assert T.read_opened(archived) == b"yesterday"
    assert sealer.run(force=True)["sealed"] == []


def test_the_walk_names_every_file_that_is_sealed_in_place_and_no_other(node):
    """The names are put together as text: each is held here to what the path itself says."""
    root = node["root"]
    for name in ("runtime/reports/a.html", "runtime/reports/sqlserver/2026/b.json", "runtime/sla/months/c.json",
                 "runtime/reports/sqlserver/d.html.tmp", "runtime/reports/.e.html", "runtime/reports/x/f.lock",
                 "runtime/output/g.xlsx", "logs/jobs_20261201.log", "logs/jobs.log", "logs/archive/jobs_20261201.log"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"x")

    walked = list(T.in_place_files(root))

    assert sorted(relative for _path, relative in walked) == [
        "logs/jobs_20261201.log", "runtime/reports/a.html", "runtime/reports/sqlserver/2026/b.json",
        "runtime/sla/months/c.json"]
    assert all(path.relative_to(root).as_posix() == relative for path, relative in walked)


def test_a_page_known_sealed_costs_a_pass_one_look_at_the_file(node, monkeypatch):
    """The daemon walks tens of thousands of pages every ten seconds, on the standby node too. A path object made for
    each, to find nothing changed, was a second of CPU a walk."""
    root = node["root"]
    for n in range(20):
        page = root / "runtime" / "reports" / f"p{n}.json"
        page.write_bytes(b"x")
        _old(page)
    sealer = sealed_node.InPlaceSealer(root, recipients=node["recipients"])
    assert len(sealer.run(force=True)["sealed"]) == 20
    looked: list[str] = []
    real = sealed_node.os.stat
    monkeypatch.setattr(sealed_node.os, "stat", lambda path, **kwargs: looked.append(str(path)) or real(path, **kwargs))
    monkeypatch.setattr(sealed_node, "Path", lambda *_a: pytest.fail("a path was made for a file that has not changed"))

    assert sealer.run(force=True) == {"sealed": [], "failed": [], "left": 0}

    pages = [path for path in looked if path.endswith(".json")]
    assert len(pages) == len(set(pages)) == 20


def test_a_page_written_again_where_it_is_is_sealed_again(node):
    """Rewritten in place, its folder says nothing changed: each file is looked at, every pass."""
    page = node["root"] / "runtime" / "reports" / "a.html"
    page.write_bytes(b"first")
    _old(page)
    sealer = sealed_node.InPlaceSealer(node["root"], recipients=node["recipients"])
    sealer.run(force=True)

    page.write_bytes(b"second")
    _old(page, 30)

    assert sealer.run(force=True)["sealed"] == ["runtime/reports/a.html"]
    assert T.read_opened(page) == b"second"


def test_a_pass_stops_at_its_budget_and_the_next_one_goes_on(node):
    root = node["root"]
    for n in range(3):
        page = root / "runtime" / "reports" / f"p{n}.json"
        page.write_bytes(b"x" * 1000)
        _old(page)
    sealer = sealed_node.InPlaceSealer(root, recipients=node["recipients"], budget_bytes=1500)
    first = sealer.run(force=True)
    assert len(first["sealed"]) == 2 and first["left"] == 1
    second = sealer.run(force=True)
    assert len(second["sealed"]) == 1 and second["left"] == 0


def test_the_web_host_serves_a_sealed_page_opened(node):
    webroot = node["root"] / "runtime"
    root = webroot / "reports"
    page = root / "server-metrics.html"
    page.write_bytes(b"<p>opened</p>")
    T.seal_in_place(page, relative="runtime/reports/server-metrics.html", recipients=node["recipients"])
    (root / "clear.html").write_bytes(b"<p>clear</p>")
    handler = make_handler(directory=str(webroot), mount="reports", latest="latest.html",
                           latest_glob="*_never.html", root=root)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        for name, body in (("server-metrics.html", b"<p>opened</p>"), ("clear.html", b"<p>clear</p>")):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/reports/{name}") as answer:
                assert answer.read() == body
                assert answer.headers.get("Content-Type", "").startswith("text/html")
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_sealed_log_is_opened_in_memory(node):
    """The assistant read a sealed log this way until 2.6.0.5 took its own file tools away; what opens one stays."""
    from dbabrain.lib import sealed_tree

    log = node["root"] / "logs" / "jobs_20261201.log"
    log.write_bytes(b"line one\nline two\n")
    T.seal_in_place(log, relative="logs/jobs_20261201.log", recipients=node["recipients"])
    assert sealed_tree.read_opened(log) == b"line one\nline two\n"


def test_the_migration_needs_only_the_public_keys_and_is_resumable(node, capsys):
    root = node["root"]
    for n in range(3):
        (root / "runtime" / "reports" / f"p{n}.html").write_bytes(b"y" * 100)
    (root / "logs" / "jobs_20261130.log").write_bytes(b"old")
    (root / "logs" / "jobs.log").write_bytes(b"live")

    first = sealed_file.run({"action": "seal-in-place", "root": str(root), "max_bytes": 150},
                            data_dir=root / "data", store_key="")
    assert first["sealed"] == 2 and first["left"] == 2 and first["proved"] == 0
    second = sealed_file.run({"action": "seal-in-place", "root": str(root)}, data_dir=root / "data",
                             store_key=PASSPHRASE)
    assert second["sealed"] == 2 and second["already_sealed"] == 2 and second["proved"] == 2
    assert not T.file_is_sealed(root / "logs" / "jobs.log")
    assert "MSSQL" not in json.dumps(second)

    code = common_cli.main(["sealed-file", json.dumps({"action": "seal-in-place", "root": str(root)})])
    answer = json.loads(capsys.readouterr().out)
    assert code == 0 and answer["data"]["already_sealed"] == 4 and "sealed 0 file(s) in place" in answer["message"]


def test_a_worker_sealed_before_gets_the_output_tmpfs_at_its_next_deploy():
    fresh = T.sealed_compose(worker_compose())
    assert "runtime/output:mode=0700" in fresh
    assert T.with_every_tmpfs(fresh) == fresh
    older = "\n".join(line for line in fresh.splitlines() if "runtime/output:" not in line) + "\n"
    # The worker's file names its image bare, as deploy-code wrote it.
    older = re.sub(r"(?m)^(\s*image:\s*)dbabrain:latest.*$", r"\g<1>dbabrain:2.88.05", older)
    plan =plan_compose(older, "dbabrain:9.9.9")
    assert "runtime/output:mode=0700" in plan.text
    assert any("runtime/output" in after for _before, after in plan.changes)
    with pytest.raises(T.SealedTreeError):
        T.with_every_tmpfs(worker_compose())


def test_a_busy_broker_socket_is_asked_again_not_failed():
    class Busy:
        def __init__(self, refusals):
            self.refusals = refusals

        def connect(self, where):
            if self.refusals:
                self.refusals -= 1
                raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")

    waits: list[float] = []
    secret_broker._connect(Busy(2), "/run/x.sock", sleep=waits.append)
    assert len(waits) == 2
    with pytest.raises(BlockingIOError):
        secret_broker._connect(Busy(99), "/run/x.sock", sleep=waits.append)


def _restore_log(root, *, hours: float):
    """The output of a restore started over MCP, its last line ``hours`` ago."""
    path = root / T.RUN_LOG_FOLDER / "20261219T060252Z_A_RESTORE.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"# restore-workflow --restore-id A_RESTORE\n")
    then = time.time() - hours * 3600
    os.utime(path, (then, then))
    return path


@pytest.mark.parametrize("hours, open_now, sealed", [(25, False, True), (23, False, False), (25, True, False)])
def test_the_output_of_a_restore_is_sealed_a_day_after_its_last_line_and_never_under_a_restore_that_runs(node, monkeypatch, hours, open_now, sealed):
    """Only ``logs/<name>_YYYYMMDD.log`` was sealed: these stayed in clear for good. Their name does not say that they are whole."""
    log = _restore_log(node["root"], hours=hours)
    monkeypatch.setattr(process_liveness, "has_open", lambda path: open_now)

    found = sealed_node.InPlaceSealer(node["root"], recipients=node["recipients"]).run(force=True)

    assert T.file_is_sealed(log) is sealed and found["failed"] == []
    assert T.read_opened(log) == b"# restore-workflow --restore-id A_RESTORE\n", "whoever reads it reads the same"


def test_the_migration_leaves_a_restore_that_runs_alone_too(node, monkeypatch):
    log = _restore_log(node["root"], hours=48)
    monkeypatch.setattr(process_liveness, "has_open", lambda path: True)
    answer = sealed_file.run({"action": "seal-in-place", "root": str(node["root"])}, data_dir=node["root"] / "data", store_key="")
    assert (answer["sealed"], answer["left"]) == (0, 1) and not T.file_is_sealed(log)


def test_a_restore_over_mcp_writes_where_the_node_seals():
    from dbabrain.mcp import entry_restore

    assert entry_restore.LOG_FOLDER.as_posix() + "/" == T.RUN_LOG_FOLDER == "logs/mcp_restores/"
    assert T.in_place_scope("logs/mcp_restores/20261219T060252Z_A_RESTORE.log")


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="read from /proc: a sealed node is on Linux")
def test_a_file_a_process_has_open_is_seen_and_a_closed_one_is_not(tmp_path):
    path = tmp_path / "run.log"
    with open(path, "wb") as out:
        child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE, stdout=out)
    try:
        assert process_liveness.has_open(path), "the child alone has it open now, as a restore has"
    finally:
        child.communicate(timeout=20)
    assert not process_liveness.has_open(path)


def test_where_nobody_can_tell_who_has_it_open_the_file_is_left(tmp_path, monkeypatch):
    path = tmp_path / "run.log"
    path.write_bytes(b"x")
    monkeypatch.setattr(process_liveness.os, "listdir", lambda *_a: (_ for _ in ()).throw(FileNotFoundError("/proc")))
    assert process_liveness.has_open(path)
