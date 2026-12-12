"""A sealed worker's files are clear only in memory, and every write goes back sealed (2.0.0, 1.500, S4).

The operator, 2026-12-02: *on the worker the json files, the data, the secrets, even the sql, py,
metric sql files must all be encrypted* - and *once dbabrain is stopped nothing shows*. A node whose
environment names ``DBABRAIN_SEALED_TREE`` keeps its files only in ``sealed/`` on disk; ``data/``,
``assets/`` and ``runtime/`` are ``tmpfs`` mounts the daemon opens the tree into at unlock. What has to
hold:

- a clear folder on a disk is refused before anything is opened into it;
- the secret store - already sealed by the passphrase - is in place before the unlock that needs it;
- at unlock every file opens to its place, so every reader is unchanged; ``config.json`` is read only
  after that;
- a write through the shared writer is sealed in the writer's own call; a write around it is sealed
  by the next pass and said as a warning; a file gone from memory is said, never removed from the tree.
"""

from __future__ import annotations

import json
import os
import time

import pytest

pytest.importorskip("pyrage")

from dbabrain.common import sealed_file  # noqa: E402
from dbabrain.jobs import sealed_node  # noqa: E402
from dbabrain.lib import errors  # noqa: E402
from dbabrain.lib import sealed_tree as T  # noqa: E402
from dbabrain.lib.json_io import atomic_write_text  # noqa: E402
from dbabrain.lib.secret_text import encrypt_secret_text  # noqa: E402
from dbabrain.lib.vault_file import new_identity  # noqa: E402

PASSPHRASE = "a passphrase for this test only"


@pytest.fixture
def node(tmp_path, monkeypatch):
    """A tool root sealed on the master's side, then its clear tree emptied - a worker after a restart."""
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    store = root / "data" / "encrypted_secret_text.json"
    store.write_text(json.dumps(encrypt_secret_text({"OTHER": "x"}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    _id, recovery = new_identity()
    sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                    data_dir=root / "data", store_key=PASSPHRASE)
    files = {"data/sql_commands.json": b'{"sql_commands": []}', "assets/tasks/33/run.sql": b"select 33;\n"}
    for relative, data in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_bytes(data)
        sealed_file.run({"action": "seal", "root": str(root), "path": relative}, data_dir=root / "data",
                        store_key="")
    tree = root / "sealed"
    (tree / "data").mkdir(exist_ok=True)
    (tree / "data" / "encrypted_secret_text.json").write_bytes(store.read_bytes())
    for folder in T.CLEAR_FOLDERS:
        for path in sorted((root / folder).rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
    monkeypatch.setenv(T.SEALED_TREE_ENV_VAR, str(tree))
    return {"root": root, "tree": tree, "files": files}


def _mounts(root, folders):
    return "".join(f"tmpfs {root / name} tmpfs rw 0 0\n" for name in folders) + "/dev/sda1 / ext4 rw 0 0\n"


def test_a_clear_folder_on_a_disk_is_refused_before_anything_opens(node):
    with pytest.raises(sealed_node.SealedNodeError, match="assets, runtime/sealed_open, .*not a tmpfs"):
        sealed_node.prepare(node["tree"], mounts_text=_mounts(node["root"], ["data"]), platform="linux")
    assert not (node["root"] / "data" / "encrypted_secret_text.json").exists()


def test_the_store_is_in_place_before_the_unlock_and_nothing_else_is(node):
    copied = sealed_node.prepare(node["tree"], mounts_text=_mounts(node["root"], T.CLEAR_FOLDERS), platform="linux")
    assert copied == ["data/encrypted_secret_text.json"]
    assert not (node["root"] / "data" / "sql_commands.json").exists()


def test_at_unlock_every_file_opens_to_its_place(node):
    sealed_node.prepare(node["tree"], mounts_text=_mounts(node["root"], T.CLEAR_FOLDERS), platform="linux")
    opened = sealed_node.open_into_memory(node["tree"], data_dir=node["root"] / "data", passphrase=PASSPHRASE)
    for relative, data in node["files"].items():
        assert (node["root"] / relative).read_bytes() == data and relative in opened


def test_a_wrong_passphrase_opens_nothing(node):
    sealed_node.prepare(node["tree"], mounts_text=_mounts(node["root"], T.CLEAR_FOLDERS), platform="linux")
    with pytest.raises(errors.InvalidConfig, match="wrong key"):
        sealed_node.open_into_memory(node["tree"], data_dir=node["root"] / "data", passphrase="not it")
    assert not (node["root"] / "data" / "sql_commands.json").exists()


@pytest.mark.skipif(os.name != "posix", reason="config.json is a link into memory: a Linux worker")
def test_config_json_is_a_link_into_memory_and_a_clear_one_on_disk_is_refused(node):
    root, tree = node["root"], node["tree"]
    (root / "config.json").write_text('{"timezone": "UTC"}', encoding="utf-8")
    sealed_file.run({"action": "seal", "root": str(root), "path": "config.json"}, data_dir=root / "data",
                    store_key="")
    sealed_node.prepare(tree, mounts_text=_mounts(root, T.CLEAR_FOLDERS), platform="linux")
    with pytest.raises(T.SealedTreeError, match="clear file on the container's disk"):
        sealed_node.open_into_memory(tree, data_dir=root / "data", passphrase=PASSPHRASE)
    (root / "config.json").unlink()
    sealed_node.open_into_memory(tree, data_dir=root / "data", passphrase=PASSPHRASE)
    assert (root / "config.json").is_symlink()
    assert (root / "config.json").resolve() == (root / T.OPENED_ELSEWHERE["config.json"]).resolve()
    atomic_write_text(root / "config.json", '{"timezone": "Asia/Ho_Chi_Minh"}\n')
    assert (root / "config.json").is_symlink(), "a write replaced the link with a file on disk"


def test_a_write_through_the_shared_writer_is_sealed_in_the_same_call(node):
    root, tree = node["root"], node["tree"]
    sealed_node.prepare(tree, mounts_text=_mounts(root, T.CLEAR_FOLDERS), platform="linux")
    sealed_node.open_into_memory(tree, data_dir=root / "data", passphrase=PASSPHRASE)
    atomic_write_text(root / "data" / "telegram_groups.json", '{"telegram_groups": [{"chat": 1}]}\n')
    check = sealed_file.run({"action": "check", "root": str(root), "path": "data/telegram_groups.json"},
                            data_dir=root / "data", store_key=PASSPHRASE)
    assert check["size_bytes"] == len('{"telegram_groups": [{"chat": 1}]}\n')
    atomic_write_text(root / "logs" / "jobs.log", "not sealed\n")
    assert not (tree / "logs").exists()


def test_the_store_written_on_the_node_goes_back_as_it_is(node):
    root, tree = node["root"], node["tree"]
    sealed_node.prepare(tree, mounts_text=_mounts(root, T.CLEAR_FOLDERS), platform="linux")
    atomic_write_text(root / "data" / "encrypted_secret_text.json", '{"a new": "envelope"}\n', private=True)
    assert (tree / "data" / "encrypted_secret_text.json").read_text(encoding="utf-8") == '{"a new": "envelope"}\n'


def test_a_write_around_the_writer_is_sealed_by_the_pass_and_said(node):
    root, tree = node["root"], node["tree"]
    sealed_node.prepare(tree, mounts_text=_mounts(root, T.CLEAR_FOLDERS), platform="linux")
    backstop = sealed_node.Backstop(tree, settle_seconds=0)
    backstop.remember(sealed_node.open_into_memory(tree, data_dir=root / "data", passphrase=PASSPHRASE))
    assert backstop.run(force=True) == {"arrived": [], "kept": [], "sealed": [], "gone": [], "refused": []}

    time.sleep(0.05)
    (root / "data" / "sql_commands.json").write_text('{"sql_commands": [1]}', encoding="utf-8")
    atomic_write_text(root / "data" / "users.json", '{"users": []}\n')
    (root / "assets" / "tasks" / "33" / "run.sql").unlink()
    found = backstop.run(force=True)
    assert (found["sealed"], found["gone"]) == (["data/sql_commands.json"], ["assets/tasks/33/run.sql"])
    assert (tree / "assets" / "tasks" / "33" / "run.sql.age").is_file(), "a file gone from memory stays sealed"
    check = sealed_file.run({"action": "check", "root": str(root), "path": "data/sql_commands.json"},
                            data_dir=root / "data", store_key=PASSPHRASE)
    assert check["size_bytes"] == len('{"sql_commands": [1]}')


def test_a_writer_s_temp_file_and_lock_are_not_files_of_the_tree(node):
    root = node["root"]
    for name in (".sql_commands.json.abc.tmp", "encrypted_secret_text.json.lock", "x.tmp"):
        assert T.relative_of(root, root / "data" / name) is None
    assert T.relative_of(root, root / "data" / "sql_commands.json") == "data/sql_commands.json"
    assert T.relative_of(root, root / "dbabrain" / "lib" / "x.py") is None


def test_a_sealed_daemon_opens_its_tree_before_it_reads_its_configuration(node, monkeypatch):
    from dbabrain.jobs import daemon

    order = []
    monkeypatch.setattr(daemon, "_open_sealed_tree", lambda tree, **_k: order.append("open") or {})

    def load_config(_path):
        order.append("config")
        raise RuntimeError("stop here")

    monkeypatch.setattr(daemon, "load_config", load_config)
    monkeypatch.setattr(daemon, "resolve_config_path", lambda *_a: node["root"] / "config.json")
    monkeypatch.setattr(daemon, "install_shutdown_handlers", lambda: None)
    assert daemon.main(["--data-dir", str(node["root"] / "data")]) != 0
    assert order == ["open", "config"]


def test_the_node_identity_outlives_a_restart_of_a_sealed_node(node):
    from dbabrain.lib import node_identity

    root, tree = node["root"], node["tree"]
    sealed_node.prepare(tree, mounts_text=_mounts(root, T.CLEAR_FOLDERS), platform="linux")
    sealed_node.open_into_memory(tree, data_dir=root / "data", passphrase=PASSPHRASE)
    made = node_identity.ensure(root / "runtime")
    vault = root / "runtime" / "certificate_vault" / "A1.age"     # the vault's own sealed copies
    vault.parent.mkdir(parents=True)
    vault.write_bytes(b"age")
    page = root / "runtime" / "reports" / "20261202_backup-restore.html"
    page.parent.mkdir(parents=True)
    page.write_text("<p>", encoding="utf-8")
    _restart(root)
    sealed_node.prepare(tree, mounts_text=_mounts(root, T.CLEAR_FOLDERS), platform="linux")
    sealed_node.open_into_memory(tree, data_dir=root / "data", passphrase=PASSPHRASE)
    assert made and node_identity.ensure(root / "runtime") == made
    assert vault.read_bytes() == b"age" and page.is_file(), "runtime/ outside the memory folders is the disk"
    assert T.relative_of(root, root / "runtime" / "node_identity") is None, "a name, kept on the disk, not sealed"


def _restart(root):
    """A container replaced: every memory folder empty, the rest of the tool root as it was."""
    for folder in T.CLEAR_FOLDERS:
        for path in sorted((root / folder).rglob("*"), reverse=True):
            path.unlink() if path.is_file() or path.is_symlink() else path.rmdir()
    if (root / "config.json").is_symlink():
        (root / "config.json").unlink()


def test_memory_holds_only_the_folders_the_tree_keeps_and_config_json():
    assert "runtime" not in T.CLEAR_FOLDERS, "runtime/ holds 20 GB of report pages on the worker: never memory"
    for folder in T.SEALED_FOLDERS:
        assert folder.rstrip("/") in T.CLEAR_FOLDERS
    for name, opened in T.OPENED_ELSEWHERE.items():
        assert name in T.SEALED_FILES and opened.split("/", 2)[:2] == ["runtime", "sealed_open"]
    # And the scratch folders (runtime/output, plan S7): memory, never sealed - a task's file, sent and gone.
    assert set(T.TMPFS_OPTIONS) == set(T.CLEAR_FOLDERS) | set(T.SCRATCH_FOLDERS)
    assert not set(T.SCRATCH_FOLDERS) & set(T.CLEAR_FOLDERS)


def test_an_export_that_lays_down_many_files_is_sealed_folder_and_all(node):
    root, tree = node["root"], node["tree"]
    bundle = root / "runtime" / "instance_bundles" / "ACME-192-0-2-115"
    (bundle / "server").mkdir(parents=True)
    (bundle / "server" / "logins.sql").write_text("-- logins\n", encoding="utf-8")
    (bundle / "manifest.json").write_text("{}\n", encoding="utf-8")
    (root / "runtime" / "output").mkdir()
    (root / "runtime" / "output" / "report.html").write_text("<p>", encoding="utf-8")
    assert T.reseal_folder(bundle) == ["runtime/instance_bundles/ACME-192-0-2-115/manifest.json",
                                       "runtime/instance_bundles/ACME-192-0-2-115/server/logins.sql"]
    assert T.reseal_folder(root / "runtime" / "output") == [], "an output is not a file of the tree"


def test_a_node_with_no_tree_writes_nothing_beside_its_files(tmp_path, monkeypatch):
    monkeypatch.delenv(T.SEALED_TREE_ENV_VAR, raising=False)
    atomic_write_text(tmp_path / "data" / "sql_commands.json", "{}\n")
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["data", "sql_commands.json"]
    assert T.reseal_folder(tmp_path / "data") == []
