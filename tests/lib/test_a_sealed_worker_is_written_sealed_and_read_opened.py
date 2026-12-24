"""The master seals what it sends a sealed worker, and opens what it reads from one (2.0.0, 1.500, S5).

A sealed worker keeps ``config.json``, ``data/`` and ``assets/`` on its disk only as ``sealed/<path>.age``
(``tests/lib/test_a_sealed_worker_keeps_its_files_in_memory.py``). The master's commands - the deploys, the
merges, the pulls, the passphrase rotation - reach those files over SSH, and each would put a clear copy
back on that disk, or read a sealed blob as configuration, if it did not know. So:

- whether a worker is sealed is read from it (its manifest), and a ``sealed/`` without one is refused;
- a write of a file the tree keeps is sealed on the master with the worker's public key, and lands in
  the tree - no clear copy on the worker; the secret store goes as it is;
- a read is opened on the master with the identity the worker's own store holds; a listing shows the
  clear names; anything else on the host is untouched;
- a file the master pushed reaches a running daemon's memory on its next pass;
- the compose file is rewritten to the sealed layout once, or refused; ``deploy-code`` and the migration
  run their one-off containers through the runner that opens the tree first.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("pyrage")

from dbabrain.common import sealed_file  # noqa: E402
from dbabrain.control import seal_worker, sealed_worker  # noqa: E402
from dbabrain.control.deploy_code import switch_script  # noqa: E402
from dbabrain.jobs import sealed_node  # noqa: E402
from dbabrain.lib import errors  # noqa: E402
from dbabrain.lib import sealed_tree as T  # noqa: E402
from conftest import worker_compose  # noqa: E402
from dbabrain.lib.remote_host import RemoteEntry  # noqa: E402
from dbabrain.lib.secret_text import encrypt_secret_text  # noqa: E402
from dbabrain.lib.vault_file import new_identity  # noqa: E402

PASSPHRASE = "a passphrase for this test only"


class LocalHost:
    """A worker host that is a folder here: the RemoteHost calls the wrapper makes, on local paths."""

    def __init__(self, base: Path) -> None:
        self.base = base

    def _p(self, remote: str) -> Path:
        return self.base / str(remote).lstrip("/")

    def exists(self, path):
        return self._p(path).exists()

    def stat(self, path):
        found = self._p(path).stat()
        return RemoteEntry(Path(path).name, found.st_size, found.st_mtime, found.st_mode)

    def listdir_attr(self, path):
        return sorted((RemoteEntry(child.name, child.stat().st_size, child.stat().st_mtime, child.stat().st_mode)
                       for child in self._p(path).iterdir()), key=lambda entry: entry.name)

    def get(self, remote, local):
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._p(remote), local)
        return {}

    def get_files(self, pairs):
        for remote, local in pairs:
            self.get(remote, local)

    def put(self, local, remote):
        self._p(remote).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, self._p(remote))
        return {}

    def put_files(self, pairs, *, on_file=None):
        for local, remote in pairs:
            self.put(local, remote)
            if on_file:
                on_file(local, remote)

    def put_bytes(self, content, remote):
        self._p(remote).parent.mkdir(parents=True, exist_ok=True)
        self._p(remote).write_bytes(content)

    def close(self):
        pass


@pytest.fixture
def worker(tmp_path):
    """A sealed worker at /opt/dbabrain on a LocalHost: a tree with one file, and its store."""
    base = tmp_path / "host"
    root = base / "opt" / "dbabrain"
    (root / "data").mkdir(parents=True)
    store = root / "data" / "encrypted_secret_text.json"
    store.write_text(json.dumps(encrypt_secret_text({"OTHER": "x"}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    _id, recovery = new_identity()
    sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                    data_dir=root / "data", store_key=PASSPHRASE)
    (root / "data" / "sql_commands.json").write_text('{"sql_commands": []}', encoding="utf-8")
    sealed_file.run({"action": "seal-tree", "root": str(root)}, data_dir=root / "data", store_key=PASSPHRASE)
    shutil.rmtree(root / "data")      # what seal-worker moves away
    host = LocalHost(base)
    wrapped = sealed_worker.worker_host(host, remote_dir="/opt/dbabrain", passphrase=lambda: PASSPHRASE)
    return {"root": root, "host": host, "client": wrapped}


def test_a_worker_with_a_tree_is_written_and_read_through_it(worker):
    assert sealed_worker.is_sealed(worker["client"])


def test_a_worker_with_no_tree_is_the_host_itself(tmp_path):
    host = LocalHost(tmp_path)
    (tmp_path / "opt" / "dbabrain" / "data").mkdir(parents=True)
    assert sealed_worker.worker_host(host, remote_dir="/opt/dbabrain") is host


def test_a_sealed_folder_without_a_manifest_is_refused(tmp_path):
    (tmp_path / "opt" / "dbabrain" / "sealed").mkdir(parents=True)
    with pytest.raises(T.SealedTreeError, match="holds no sealed_tree.json"):
        sealed_worker.worker_host(LocalHost(tmp_path), remote_dir="/opt/dbabrain")


def test_a_pushed_file_lands_sealed_and_no_clear_copy_reaches_the_worker(worker, tmp_path):
    local = tmp_path / "sql_targets.json"
    local.write_text('{"sql_targets": [1]}', encoding="utf-8")
    worker["client"].put_files([(local, "/opt/dbabrain/data/sql_targets.json")])
    root = worker["root"]
    assert not (root / "data" / "sql_targets.json").exists()
    blob = (root / "sealed" / "data" / "sql_targets.json.age").read_bytes()
    assert b"sql_targets" not in blob
    back = tmp_path / "back.json"
    worker["client"].get("/opt/dbabrain/data/sql_targets.json", back)
    assert back.read_text(encoding="utf-8") == '{"sql_targets": [1]}'


def test_a_read_opens_here_and_a_listing_shows_the_clear_names(worker, tmp_path):
    client = worker["client"]
    assert client.listdir("/opt/dbabrain/data") == ["encrypted_secret_text.json", "sql_commands.json"]
    out = tmp_path / "sql_commands.json"
    client.get_files([("/opt/dbabrain/data/sql_commands.json", out)])
    assert out.read_text(encoding="utf-8") == '{"sql_commands": []}'
    assert client.exists("/opt/dbabrain/data/sql_commands.json")


def test_the_secret_store_goes_and_comes_as_it_is(worker, tmp_path):
    client = worker["client"]
    store = worker["root"] / "sealed" / "data" / "encrypted_secret_text.json"
    held = store.read_bytes()     # holds the worker's identity already: it goes byte for byte
    client.put_bytes(held, "/opt/dbabrain/data/encrypted_secret_text.json")
    assert store.read_bytes() == held
    local = tmp_path / "back.json"
    client.get("/opt/dbabrain/data/encrypted_secret_text.json", local)
    assert local.read_bytes() == held
    with pytest.raises(errors.InvalidConfig):     # a store this cannot read is not sent: it could not keep the identity
        client.put_bytes(b'{"an": "envelope"}', "/opt/dbabrain/data/encrypted_secret_text.json")
    assert store.read_bytes() == held


def test_a_file_the_tree_does_not_keep_is_left_to_the_host(worker, tmp_path):
    local = tmp_path / "image.tar"
    local.write_bytes(b"tar")
    worker["client"].put(local, "/opt/dbabrain/runtime/images/image.tar")
    assert (worker["root"] / "runtime" / "images" / "image.tar").read_bytes() == b"tar"


def test_a_read_without_the_passphrase_is_refused_by_name(worker, tmp_path):
    client = sealed_worker.worker_host(worker["host"], remote_dir="/opt/dbabrain", passphrase=lambda: "")
    with pytest.raises(T.SealedTreeError, match="none was given"):
        client.get("/opt/dbabrain/data/sql_commands.json", tmp_path / "x.json")


def test_a_file_the_master_pushed_reaches_a_running_daemon_s_memory(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    store = root / "data" / "encrypted_secret_text.json"
    store.write_text(json.dumps(encrypt_secret_text({}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    _id, recovery = new_identity()
    sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                    data_dir=root / "data", store_key=PASSPHRASE)
    sealed_file.run({"action": "seal-tree", "root": str(root)}, data_dir=root / "data", store_key=PASSPHRASE)
    tree = root / "sealed"
    identity = sealed_node.identity_of(tree, data_dir=root / "data", passphrase=PASSPHRASE)
    backstop = sealed_node.Backstop(tree, identity=identity, settle_seconds=0)
    backstop.remember(T.open_tree(tree, identity))
    # The master seals with the public halves only, into the tree.
    T.seal_into(tree, "data/telegram_groups.json", b'{"telegram_groups": []}', mode=0o644)
    found = backstop.run(force=True)
    assert found["arrived"] == ["data/telegram_groups.json"]
    assert (root / "data" / "telegram_groups.json").read_bytes() == b'{"telegram_groups": []}'
    assert backstop.run(force=True)["arrived"] == []
    # A file copied under another name does not open as that file: memory keeps what it had.
    (tree / "data" / "users.json.age").write_bytes((tree / "data" / "telegram_groups.json.age").read_bytes())
    assert backstop.run(force=True)["refused"][0].startswith("data/users.json")
    assert not (root / "data" / "users.json").exists()


def test_the_runner_opens_the_tree_runs_the_command_and_answers_its_code(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text(
        json.dumps(encrypt_secret_text({}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    _id, recovery = new_identity()
    sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                    data_dir=root / "data", store_key=PASSPHRASE)
    (root / "data" / "sql_commands.json").write_text("{}", encoding="utf-8")
    sealed_file.run({"action": "seal-tree", "root": str(root)}, data_dir=root / "data", store_key=PASSPHRASE)
    (root / "data" / "sql_commands.json").unlink()
    (root / "sealed" / "data" / "encrypted_secret_text.json").write_bytes(
        (root / "data" / "encrypted_secret_text.json").read_bytes())
    monkeypatch.setenv(T.SEALED_TREE_ENV_VAR, str(root / "sealed"))
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", PASSPHRASE)
    # On Linux the runner refuses folders that are not a tmpfs: here they are said to be.
    monkeypatch.setattr(sealed_node, "_mounts",
                        lambda: "".join(f"tmpfs {root / name} tmpfs rw 0 0\n" for name in T.CLEAR_FOLDERS))
    probe = f"import pathlib,sys; sys.exit(0 if pathlib.Path({str(root / 'data' / 'sql_commands.json')!r}).exists() else 5)"
    assert sealed_node.main([sys.executable, "-c", probe]) == 0
    assert sealed_node.main([sys.executable, "-c", "import sys; sys.exit(7)"]) == 7


def test_seal_tree_seals_every_file_the_tree_keeps_and_proves_each(tmp_path):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text(
        json.dumps(encrypt_secret_text({}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    (root / "config.json").write_text("{}", encoding="utf-8")
    (root / "assets" / "tasks").mkdir(parents=True)
    (root / "assets" / "tasks" / "run.sql").write_text("select 1;", encoding="utf-8")
    (root / "runtime" / "output").mkdir(parents=True)
    (root / "runtime" / "output" / "report.html").write_text("<p>", encoding="utf-8")
    _id, recovery = new_identity()
    sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                    data_dir=root / "data", store_key=PASSPHRASE)
    answer = sealed_file.run({"action": "seal-tree", "root": str(root)}, data_dir=root / "data",
                             store_key=PASSPHRASE)
    assert answer["files"] == 3 and answer["kept_as_is"] == ["data/encrypted_secret_text.json"]
    assert sorted(p.relative_to(root / "sealed").as_posix() for p in (root / "sealed").rglob("*.age")) == \
        ["assets/tasks/run.sql.age", "config.json.age"]
    assert (root / "config.json").exists(), "the clear files stay for the caller to move"
    again = sealed_file.run({"action": "seal-tree", "root": str(root)}, data_dir=root / "data", store_key=PASSPHRASE)
    assert again["listing_sha256"] == answer["listing_sha256"]


def test_the_compose_file_is_rewritten_to_the_sealed_layout_once():
    text = worker_compose()
    assert not T.compose_is_sealed(text), "a comment showing the layout is not the layout"
    sealed = T.sealed_compose(text)
    assert T.compose_is_sealed(sealed) and T.sealed_compose(sealed) == sealed
    for gone in ("./config.json:", "./data:", "./assets:"):
        assert not any(line.strip().startswith(f"- {gone}") for line in sealed.splitlines())
    assert "      - ./runtime:/app/tools/dbabrain/runtime" in sealed.splitlines(), "report pages stay on the disk"
    assert "      - ./sealed:/app/tools/dbabrain/sealed" in sealed.splitlines()
    assert "      DBABRAIN_SEALED_TREE: /app/tools/dbabrain/sealed" in sealed.splitlines()
    for folder in T.CLEAR_FOLDERS:
        assert any(line.strip().startswith(f"- /app/tools/dbabrain/{folder}:mode=0700") for line in sealed.splitlines())
    assert "      - ./logs:/app/tools/dbabrain/logs" in sealed.splitlines()


def test_a_compose_file_of_another_layout_is_refused_not_half_rewritten():
    with pytest.raises(T.SealedTreeError, match="no bind of"):
        T.sealed_compose("services:\n  dbabrain:\n    volumes:\n      - ./data:/app/tools/dbabrain/data\n")


def test_deploy_code_runs_its_one_off_containers_through_the_runner_on_a_sealed_worker():
    sealed = switch_script("/opt/dbabrain", "dbabrain", sealed=True, before_compose="b/docker-compose.yml.before")
    clear = switch_script("/opt/dbabrain", "dbabrain", before_compose="b/docker-compose.yml.before")
    assert sealed.count("python -m dbabrain.jobs.sealed_node dbabrain") == 4
    assert "sealed_node" not in clear


def test_the_migration_s_script_mounts_the_tree_and_carries_no_passphrase():
    script = seal_worker.seal_script(remote_dir="/opt/dbabrain", service="dbabrain", tool_root="/app/tools/dbabrain",
                                     recovery_recipients=["age1wujcyqhx9flw37xl2smfqzn3l8cmhkhrrcd8tgga3pxm4w96m3nq4zstyf"])
    assert script.count("-v /opt/dbabrain/sealed.new:/app/tools/dbabrain/sealed") == 2, "built aside, renamed when complete"
    assert '"action": "init"' in script and '"action": "seal-tree"' in script
    assert PASSPHRASE not in script and "DBABRAIN_SECRET_KEY=" not in script.split("sh -c", 1)[0]


def test_the_migration_reads_the_seal_tree_answer_out_of_the_run_s_output():
    output = ('{"success": true, "data": {"action": "init"}}\n'
              'noise\n{"success": true, "data": {"action": "seal-tree", "files": 12, "kept_as_is": []}}\n')
    assert seal_worker.seal_tree_answer(output)["files"] == 12
    assert seal_worker.seal_tree_answer("no json here") == {}


def test_the_migration_needs_a_recovery_key_and_the_passphrase_before_it_touches_anything():
    with pytest.raises(seal_worker.SealWorkerRefused, match="recovery-recipient"):
        seal_worker.seal_worker(host="h", user="u", password="p", secret_key=PASSPHRASE, recovery_recipients=[],
                                apply=True)
    with pytest.raises(seal_worker.SealWorkerRefused, match="passphrase is required"):
        seal_worker.seal_worker(host="h", user="u", password="p", secret_key="", apply=True,
                                recovery_recipients=["age1wujcyqhx9flw37xl2smfqzn3l8cmhkhrrcd8tgga3pxm4w96m3nq4zstyf"])


# --------------------------------------------------------------------------- #
# What a review of S3-S5 found before the worker was sealed (2026-12-02)
# --------------------------------------------------------------------------- #
def _store_values(path: Path) -> dict:
    from dbabrain.lib.secret_text import decrypt_secret_text

    return decrypt_secret_text(json.loads(path.read_text(encoding="utf-8")), PASSPHRASE)


def test_a_deploy_of_the_master_s_store_keeps_the_worker_s_tree_identity(worker, tmp_path):
    root = worker["root"]
    held = _store_values(root / "sealed" / "data" / "encrypted_secret_text.json")[T.DEFAULT_IDENTITY_REF]
    master_store = tmp_path / "encrypted_secret_text.json"   # the master's: no identity in it
    master_store.write_text(json.dumps(encrypt_secret_text({"NEW_REF": "y"}, PASSPHRASE, iterations=1000)),
                            encoding="utf-8")
    worker["client"].put_files([(master_store, "/opt/dbabrain/data/encrypted_secret_text.json")])
    sent = _store_values(root / "sealed" / "data" / "encrypted_secret_text.json")
    assert sent["NEW_REF"] == "y", "the master's store went"
    assert sent[T.DEFAULT_IDENTITY_REF] == held, "with the worker's identity in it: the tree still opens"
    worker["client"].put_bytes(master_store.read_bytes(), "/opt/dbabrain/data/encrypted_secret_text.json")
    assert _store_values(root / "sealed" / "data" / "encrypted_secret_text.json")[T.DEFAULT_IDENTITY_REF] == held


def test_a_store_holding_another_identity_is_refused_and_nothing_is_sent(worker, tmp_path):
    root = worker["root"]
    before = (root / "sealed" / "data" / "encrypted_secret_text.json").read_bytes()
    other, _r = new_identity()
    wrong = tmp_path / "encrypted_secret_text.json"
    wrong.write_text(json.dumps(encrypt_secret_text({T.DEFAULT_IDENTITY_REF: other}, PASSPHRASE, iterations=1000)),
                     encoding="utf-8")
    with pytest.raises(T.SealedTreeError, match="lock the worker out"):
        worker["client"].put_files([(wrong, "/opt/dbabrain/data/encrypted_secret_text.json")])
    assert (root / "sealed" / "data" / "encrypted_secret_text.json").read_bytes() == before


@pytest.mark.skipif(sys.platform == "win32" or not hasattr(__import__("os"), "geteuid")
                    or __import__("os").geteuid() != 0, reason="ownership is root's to give, on Linux")
def test_a_file_the_container_seals_keeps_the_owner_of_the_tree(tmp_path):
    import os

    tree = tmp_path / "sealed"
    tree.mkdir()
    os.chown(tree, 1234, 1234)
    T.write_bytes(tree / "data" / "deep" / "x.age", b"blob", mode=0o600)
    for made in (tree / "data", tree / "data" / "deep", tree / "data" / "deep" / "x.age"):
        assert (made.stat().st_uid, made.stat().st_gid) == (1234, 1234), made


def _running(tmp_path):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text(
        json.dumps(encrypt_secret_text({}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    _id, recovery = new_identity()
    sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                    data_dir=root / "data", store_key=PASSPHRASE)
    (root / "data" / "sql_commands.json").write_text('{"v": "A"}', encoding="utf-8")
    sealed_file.run({"action": "seal-tree", "root": str(root)}, data_dir=root / "data", store_key=PASSPHRASE)
    tree = root / "sealed"
    identity = sealed_node.identity_of(tree, data_dir=root / "data", passphrase=PASSPHRASE)
    clock = {"now": 10_000_000_000.0}
    backstop = sealed_node.Backstop(tree, identity=identity, wall=lambda: clock["now"])
    backstop.remember(T.open_tree(tree, identity))
    return root, tree, backstop, clock


def test_a_write_here_wins_over_an_older_seal_of_its_own_and_is_never_rolled_back(tmp_path):
    root, tree, backstop, clock = _running(tmp_path)
    clear = root / "data" / "sql_commands.json"
    T.seal_into(tree, "data/sql_commands.json", b'{"v": "B"}', mode=0o644)    # a writer sealed B ...
    clear.write_bytes(b'{"v": "C"}')                                         # ... then wrote C, not sealed yet
    found = backstop.run(force=True)
    assert clear.read_bytes() == b'{"v": "C"}', "memory is never put back to what it held before"
    assert found["kept"] == ["data/sql_commands.json"] and found["arrived"] == []
    assert T.open_one(tree, "data/sql_commands.json", backstop.identity)[0] == b'{"v": "C"}', "and C is sealed"


def test_a_file_still_being_written_waits_for_the_next_pass(tmp_path):
    import os

    root, tree, backstop, clock = _running(tmp_path)
    clear = root / "data" / "sql_commands.json"
    clear.write_bytes(b'{"v": "D"}')
    os.utime(clear, (clock["now"] - 0.5, clock["now"] - 0.5))
    assert backstop.run(force=True)["sealed"] == [], "half a second old: its writer may be sealing it"
    clock["now"] += 5
    assert backstop.run(force=True)["sealed"] == ["data/sql_commands.json"]


def test_a_store_still_being_uploaded_is_not_taken_into_memory(tmp_path):
    import os

    root, tree, backstop, clock = _running(tmp_path)
    store = tree / "data" / "encrypted_secret_text.json"
    good = (root / "data" / "encrypted_secret_text.json").read_bytes()
    store.write_bytes(good[: len(good) // 2])
    os.utime(store, (clock["now"] - 60, clock["now"] - 60))
    found = backstop.run(force=True)
    assert found["refused"] and (root / "data" / "encrypted_secret_text.json").read_bytes() == good


def test_init_uses_again_an_identity_a_stopped_run_left_in_the_store(tmp_path):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text(
        json.dumps(encrypt_secret_text({}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    _id, recovery = new_identity()
    first = sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                            data_dir=root / "data", store_key=PASSPHRASE)
    shutil.move(str(root / "sealed"), str(tmp_path / "failed_seal"))      # what seal-worker does on a stop
    again = sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                            data_dir=root / "data", store_key=PASSPHRASE)
    assert (first["identity_reused"], again["identity_reused"]) == (False, True)
    assert again["recipient"] == first["recipient"]


def test_a_config_json_that_is_a_link_into_memory_still_names_the_tool_root_s_data(tmp_path):
    import os

    from dbabrain.reports import service
    from dbabrain.sre import cli as sre_cli

    root = tmp_path / "root"
    (root / "runtime" / "sealed_open").mkdir(parents=True)
    (root / "runtime" / "sealed_open" / "config.json").write_text("{}", encoding="utf-8")
    try:
        os.symlink(root / "runtime" / "sealed_open" / "config.json", root / "config.json")
    except OSError:
        pytest.skip("this account may not make a symbolic link")
    assert service._data_dir_from_config_path(root / "config.json") == root / "data"
    assert Path(sre_cli._resolve_data_dir(str(root / "config.json"), None)) == root / "data"


def test_upgrade_config_keeps_its_copies_in_memory_on_a_sealed_node(tmp_path, monkeypatch):
    from dbabrain.common import config_upgrade

    source = Path(config_upgrade.__file__).read_text(encoding="utf-8")
    assert '"runtime" / "sealed_open" / "config_upgrade"' in source and "tree_from_env()" in source


def test_every_sealed_file_action_answers_through_common_cli(tmp_path, monkeypatch, capsys):
    """The migration runs these through ``common.cli``, not this module: the rehearsal of 2026-12-02 found
    ``seal-tree`` sealing every file and then dying on the command's own message (a KeyError)."""
    from dbabrain.common import cli as common_cli
    from dbabrain.lib import paths

    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text(
        json.dumps(encrypt_secret_text({}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    (root / "data" / "sql_commands.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(paths, "DEFAULT_DATA_DIR", root / "data")
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", PASSPHRASE)
    _id, recovery = new_identity()
    requests = [{"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                {"action": "seal", "root": str(root), "path": "data/sql_commands.json"},
                {"action": "seal-tree", "root": str(root)},
                {"action": "seal-in-place", "root": str(root)},
                {"action": "check", "root": str(root), "path": "data/sql_commands.json"},
                {"action": "open", "root": str(root), "path": "data/sql_commands.json",
                 "out": str(tmp_path / "opened.json")}]
    assert set(sealed_file.ACTIONS) == {request["action"] for request in requests}, "every action is tried here"
    for request in requests:
        capsys.readouterr()
        code = common_cli.main(["sealed-file", json.dumps(request)])
        answer = json.loads(capsys.readouterr().out)
        assert code == 0 and answer["success"], (request["action"], answer)
        assert answer["message"]


def test_a_changed_passphrase_reaches_a_sealed_workers_store_and_its_tree_still_opens(worker, tmp_path, monkeypatch):
    """The store that goes out is opened on its way, to hold this worker's identity in it. A passphrase change opened the
    new one with the old passphrase there: it failed at that step, the runtime store already moved and the containers down."""
    from dbabrain.control import passphrase_rotation as R
    from dbabrain.db import passphrase_rotation as P
    from dbabrain.lib import secret_text

    new = "another passphrase for this test only"
    data = tmp_path / "master"
    data.mkdir()
    (data / secret_text.ENCRYPTED_SECRET_TEXT_FILENAME).write_text(
        json.dumps(encrypt_secret_text({"SSH": "pw"}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    monkeypatch.setattr(R, "worker_connect", lambda *_a, **_k: worker["client"])
    monkeypatch.setattr(R, "ssh_run", lambda *_a, **_k: 0)
    monkeypatch.setattr(R, "_store_target", lambda _path, key: key)
    monkeypatch.setattr(R._support, "_STORE_KEY", [])
    monkeypatch.setattr(R.worker_unlock, "unlock_worker", lambda *_a, **_k: 0)
    monkeypatch.setattr(P, "plan", lambda _t, *, old_passphrase: {"repository_keys": {"active": 0, "retired": 0,
                                                                                      "not_opening": []}})
    monkeypatch.setattr(P, "reseal_all", lambda _t, **_k: {"repository_keys": []})
    node = R.RotatedNode("w", "192.0.2.10", "dev", 22, "/opt/dbabrain", "dbabrain", "SSH")

    assert R.rotate_passphrase([node], old_key=PASSPHRASE, new_key=new, apply=True, data_dir=data,
                               say=lambda _line: None) == 0

    opened = sealed_worker.worker_host(worker["host"], remote_dir="/opt/dbabrain", passphrase=lambda: new)
    opened.get("/opt/dbabrain/data/sql_commands.json", tmp_path / "back.json")
    assert json.loads((tmp_path / "back.json").read_text(encoding="utf-8")) == {"sql_commands": []}
    before = sealed_worker.worker_host(worker["host"], remote_dir="/opt/dbabrain", passphrase=lambda: PASSPHRASE)
    with pytest.raises(Exception):  # noqa: B017 - the old passphrase opens nothing there now
        before.identity()
