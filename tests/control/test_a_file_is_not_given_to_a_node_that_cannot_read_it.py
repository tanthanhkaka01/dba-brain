"""A push brings a configuration file and no code, so the node's own reader is asked first.

A reader refuses a whole file for one field it does not know. A file of this version pushed to a node of the one before
therefore stops what reads it - every page build for one field of the report file, every metric for one of the metric
file, the console at its next start for a level the older code never heard of - and the master cannot see it coming: by
the master's models the file is right. It was kept from happening three times by somebody trying the file on the old code
by hand, and by nothing else.

The node here is a stand-in, never SSH: it takes the script the push would run on the host, reads it as the shell would,
and runs the same Python program on a copy of the package - this tree's, or one whose code does not know a field the
file has. So what is held is the program itself, on the code of a node, and not a description of it.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import shipped_config

import dbabrain
from dbabrain.control import cli, deploy as deploy_ops, node_reader
from dbabrain.db import config_sync
from dbabrain.db.config_store import ConfigStore
from dbabrain.lib.remote_host import RemoteError, RemoteRun

PACKAGE = Path(dbabrain.__file__).resolve().parent
FIELD = "min_level_read_config"
HOST = "node.example.com"


def _code(folder: Path, *, without: str = "", version: str = "") -> Path:
    """A node's installed code: what the reader needs of the package, optionally of a version without one field."""
    for part in ("lib", "common/catalogue"):
        shutil.copytree(PACKAGE / part, folder / "dbabrain" / part, ignore=shutil.ignore_patterns("__pycache__"))
    for part in ("__init__.py", "common/__init__.py"):
        shutil.copy(PACKAGE / part, folder / "dbabrain" / part)
    if without:
        models = folder / "dbabrain" / "lib" / "models.py"
        text, taken = re.subn(rf"^        {without}: .*\n", "", models.read_text(encoding="utf-8"), flags=re.M)
        assert taken == 1
        models.write_text(text, encoding="utf-8")
    if version:
        (folder / "dbabrain" / "lib" / "version.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    return folder


@pytest.fixture(scope="module")
def older_code(tmp_path_factory) -> Path:
    return _code(tmp_path_factory.mktemp("older"), without=FIELD, version="0.0.1")


@pytest.fixture(scope="module")
def same_code(tmp_path_factory) -> Path:
    return _code(tmp_path_factory.mktemp("same"))


class Node:
    """The host of a node: it runs what the push hands it, on the code its container has."""

    def __init__(self, code: Path, *, down: str = "", then=lambda: None) -> None:
        self.code, self.down, self.then, self.asked = code, down, then, []

    def run_script(self, script: str, *, stdin: str | None = None, timeout_seconds=None) -> RemoteRun:
        self.asked.append((script, stdin))
        words = shlex.split(script, comments=True)
        assert words[:5] == ["docker", "exec", "-i", "dbabrain", "python"]
        if self.down:
            return RemoteRun(1, "", self.down)
        done = subprocess.run([sys.executable, *words[5:]], input=str(stdin).encode(), cwd=self.code,
                              capture_output=True, check=False)
        self.then()
        return RemoteRun(done.returncode, done.stdout.decode(), done.stderr.decode())

    def close(self) -> None:
        pass


@pytest.fixture()
def master(tmp_path: Path, monkeypatch) -> SimpleNamespace:
    """A master whose web console file is of this version, a store that still holds the one before, and one node."""
    data = tmp_path / "data"
    data.mkdir()
    for name in ("webhost_config.json", "data_files.json", "config_catalog.json"):
        shutil.copy(shipped_config(name), data / name)
    path = data / "webhost_config.json"
    new = json.loads(path.read_text(encoding="utf-8-sig"))
    assert FIELD in new["web"]
    old = {**new, "web": {key: value for key, value in new["web"].items() if key != FIELD}}
    path.write_text(json.dumps(old, indent=4) + "\n", encoding="utf-8")
    store = ConfigStore(tmp_path / "store.sqlite")
    config_sync.sync(store, data_dir=data, files=["webhost_config.json"], actor="setup")
    path.write_text(json.dumps(new, indent=4) + "\n", encoding="utf-8")

    uploaded: list[str] = []
    seen = SimpleNamespace(data=data, file=path, store=store, uploaded=uploaded, node=None)
    monkeypatch.setattr("dbabrain.lib.paths.DEFAULT_DATA_DIR", data)
    monkeypatch.setattr("dbabrain.lib.config.load_config", lambda *_a, **_k: SimpleNamespace())
    monkeypatch.setattr(ConfigStore, "from_config", classmethod(lambda cls, _config: store))
    monkeypatch.setattr(cli, "DBABRAIN_ROOT", tmp_path)
    monkeypatch.setattr(cli, "worker_nodes", lambda: (SimpleNamespace(
        node_id="node-a", host=HOST, container="dbabrain", remote_dir="/opt/dbabrain"),))
    monkeypatch.setattr(cli, "ssh_connect", lambda *_a: seen.node)
    monkeypatch.setattr(deploy_ops, "worker_connect", lambda *_a, **_k: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(deploy_ops.sealed_worker, "is_sealed", lambda _client: False)
    monkeypatch.setattr(deploy_ops, "reclaim_worker_files", lambda **_k: None)
    monkeypatch.setattr(deploy_ops, "sftp_put_files", lambda _client, pairs, on_file=None: uploaded.extend(
        remote for _local, remote in pairs))
    return seen


def _push(*more: str, password: str = "p", drift: str = "keep") -> int:
    try:
        return cli.main(["deploy", "--type", "config", "--node", "node-a", "--user", "u",
                         *(["--password", password] if password else []), "--on-config-drift", drift,
                         "--file-name", "webhost_config.json", *more])
    except SystemExit as exc:
        return int(exc.code)


def _in_store(master) -> dict:
    return config_sync.store_payload(master.store, config_sync.spec_for("webhost_config.json", data_dir=master.data))["web"]


def test_a_file_the_nodes_version_cannot_read_is_refused_in_its_readers_words_and_nothing_is_written(
        master, older_code, capsys) -> None:
    master.node = Node(older_code)
    before = master.file.read_bytes()

    assert _push() == 2

    said = capsys.readouterr().err
    assert "node node-a (dbabrain 0.0.1)" in said, "the node and its version"
    assert "webhost_config.json cannot be read" in said and f"{FIELD}: Extra inputs are not permitted" in said
    assert "give the node that code first (deploy-code)" in said and "one version number" not in said
    assert master.uploaded == [] and master.file.read_bytes() == before
    assert FIELD not in _in_store(master), "the answer to the drift was known and was not applied"


def test_a_node_built_before_this_tree_changed_is_told_apart_from_one_of_another_number(
        master, tmp_path_factory, capsys) -> None:
    """The number is bumped at a build, so the code of a master is often ahead of a node that states the same one."""
    master.node = Node(_code(tmp_path_factory.mktemp("same-number"), without=FIELD))
    assert _push() == 2
    said = capsys.readouterr().err
    assert "give the node that code first" in said and "Both state one version number" in said


def test_a_refusal_of_the_stores_own_text_does_not_say_that_this_master_reads_it(master, same_code, capsys) -> None:
    """With *adopt* what lands is the store's, and nobody has judged it before the node."""
    broken = json.loads(master.file.read_text(encoding="utf-8"))
    broken["web"]["a_field_of_nobody"] = 1
    good = master.file.read_bytes()
    master.file.write_text(json.dumps(broken), encoding="utf-8")
    config_sync.sync(master.store, data_dir=master.data, files=["webhost_config.json"], actor="setup")
    master.file.write_bytes(good)
    master.node = Node(same_code)
    assert _push(drift="adopt") == 2
    said = capsys.readouterr().err
    assert "a_field_of_nobody" in said and "the store's text" in said and "own code" not in said
    assert master.file.read_bytes() == good


def test_one_file_the_node_cannot_read_keeps_every_file_of_the_push_back(master, older_code) -> None:
    master.node = Node(older_code)
    assert _push("--file-name", "data_files.json", "--file-name", "config_catalog.json") == 2
    assert master.uploaded == []


def test_a_node_that_reads_the_file_is_given_it_and_the_store_is_synced(master, same_code, capsys) -> None:
    master.node = Node(same_code)

    assert _push() == 0

    assert master.uploaded == ["/opt/dbabrain/data/webhost_config.json"]
    assert FIELD in _in_store(master)
    assert "was asked: it reads webhost_config.json" in capsys.readouterr().out


def test_the_node_is_asked_about_the_bytes_that_will_land_and_with_adopt_those_are_the_stores(master, older_code) -> None:
    """The master's file is the one the old node cannot read; what *adopt* ships is not that file."""
    master.node = Node(older_code)

    assert _push(drift="adopt") == 0

    (_script, question), = master.node.asked
    handed = base64.b64decode(json.loads(question)["webhost_config.json"])
    assert handed == master.file.read_bytes(), "the bytes asked about are the ones that were shipped"
    assert FIELD not in json.loads(handed)["web"]
    assert master.uploaded == ["/opt/dbabrain/data/webhost_config.json"]


def test_the_question_leaves_nothing_on_the_node_and_no_value_on_a_command_line(master, same_code) -> None:
    before = sorted(same_code.rglob("*"))
    cookie = "a-cookie-name-seen-nowhere-else"
    payload = json.loads(master.file.read_text(encoding="utf-8"))
    payload["web"]["cookie_name"] = cookie
    master.file.write_text(json.dumps(payload), encoding="utf-8")
    master.node = Node(same_code)

    assert _push() == 0

    (script, question), = master.node.asked
    assert "cookie" not in script and "webhost_config" not in script, "the script is a file on the host while it runs"
    assert question.count("\n") == 1, "one line: the end of the question needs no end of the session's stdin"
    assert sorted(same_code.rglob("*")) == before, "not even bytecode"


@pytest.mark.parametrize("why", ["Error response from daemon: container 0a1b is not running",
                                 "Error response from daemon: No such container: dbabrain"])
def test_a_node_that_cannot_be_asked_is_given_nothing_and_the_push_says_why(master, same_code, capsys, why) -> None:
    master.node = Node(same_code, down=why)

    assert _push() == 2

    said = capsys.readouterr().err
    assert why in said and "--push-when-not-asked" in said
    assert master.uploaded == [] and FIELD not in _in_store(master)


def test_a_host_that_does_not_answer_is_a_node_that_was_not_asked(master, capsys) -> None:
    def refuse(*_a, **_k):
        raise RemoteError("u@node.example.com: timed out")

    master.node = SimpleNamespace(run_script=refuse, close=lambda: None)
    assert _push() == 2
    assert "could not be asked" in capsys.readouterr().err and master.uploaded == []


def test_the_operator_may_push_to_a_node_that_is_down_and_is_told_it_was_not_asked(master, same_code, capsys) -> None:
    master.node = Node(same_code, down="Error response from daemon: container 0a1b is not running")
    assert _push("--push-when-not-asked") == 0
    assert "was NOT asked" in capsys.readouterr().err
    assert master.uploaded == ["/opt/dbabrain/data/webhost_config.json"]


def test_that_flag_does_not_open_a_node_that_answered_no(master, older_code) -> None:
    master.node = Node(older_code)
    assert _push("--push-when-not-asked") == 2
    assert master.uploaded == []


def test_a_dry_run_asks_too_and_changes_nothing(master, older_code, capsys) -> None:
    master.node = Node(older_code)

    assert _push("--dry-run") == 0

    said = capsys.readouterr()
    assert f"{FIELD}: Extra inputs are not permitted" in said.err and "a real push would stop here" in said.err
    assert master.uploaded == [] and FIELD not in _in_store(master)


def test_a_dry_run_with_no_passphrase_reaches_no_host_and_says_the_node_was_not_asked(master, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "resolve_password", lambda *_a, **_k: pytest.fail("a plan asks for no password"))
    assert _push("--dry-run", password="") == 0
    assert "the node was not asked" in capsys.readouterr().err


def test_a_file_changed_after_the_node_was_asked_is_not_shipped(master, same_code, capsys) -> None:
    master.node = Node(same_code, then=lambda: master.file.write_text('{"web": {"a_later_edit": 1}}', encoding="utf-8"))
    assert _push() == 2
    assert "changed since the node was asked" in capsys.readouterr().err and master.uploaded == []


def _targets(**changed) -> bytes:
    document = json.loads(shipped_config("sql_targets.json").read_text(encoding="utf-8-sig"))
    document["sql_targets"][0].update(changed)
    return json.dumps(document).encode()


def test_an_active_record_the_node_would_leave_out_stops_the_push_and_an_inactive_one_is_said(same_code) -> None:
    """A reader does not refuse such a file: it leaves the record out, and the task stops running with no error."""
    def ask(**changed):
        return node_reader.ask(Node(same_code), container="dbabrain", node="node-a",
                               documents={"sql_targets.json": _targets(a_field_of_another_version=1, **changed)})

    active, inactive = ask(active=True), ask(active=False)
    assert not active.ok and "(ACTIVE) would be left out" in active.refused[0]
    assert "a_field_of_another_version" in active.refused[0]
    assert inactive.ok and "(inactive) would be left out" in inactive.notes[0]


def test_a_file_that_is_no_json_is_refused_by_the_node_and_its_text_is_not_repeated(same_code) -> None:
    answer = node_reader.ask(Node(same_code), container="dbabrain", node="node-a",
                             documents={"sql_targets.json": b'{"password": "in-clear", '})
    assert not answer.ok and "in-clear" not in " ".join(answer.refused)


def test_a_node_whose_code_has_no_such_reader_was_not_asked(tmp_path) -> None:
    (tmp_path / "dbabrain" / "lib").mkdir(parents=True)
    (tmp_path / "dbabrain" / "__init__.py").write_text("", encoding="utf-8")
    with pytest.raises(node_reader.NodeNotAsked, match="config_check"):
        node_reader.ask(Node(tmp_path), container="dbabrain", node="node-a", documents={"sql_targets.json": b"{}"})


def test_a_push_says_which_file_holds_only_from_the_next_start_of_a_service(master, same_code, capsys) -> None:
    master.node = Node(same_code)
    assert _push("--file-name", "config_catalog.json") == 0
    said = capsys.readouterr().out
    assert "NOTE: data/webhost_config.json is read once, at a start, by the web console" in said
    assert "data/config_catalog.json is read once" not in said
