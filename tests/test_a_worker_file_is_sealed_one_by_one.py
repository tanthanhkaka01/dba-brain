"""A worker's files are sealed at rest, one age file for one file (2.0.0, item 1.500, plan S3).

The operator, 2026-12-02: *on the worker the json files, the data, the secrets, even the sql, py,
metric sql files must all be encrypted* - and the master may stay clear. ``data/x.json`` is kept as
``sealed/data/x.json.age``, for the tree's own age identity (in the node's encrypted store, so the
passphrase stays the one secret) and the operator's offline recovery key. What has to hold:

- every byte comes back, a binary and an executable's mode included;
- a sealed file opens only as the file it was sealed as: moved to another name, or changed, it is
  refused - never read as some other configuration;
- sealing needs only the public halves, so a master seals for a worker without its passphrase;
- the recovery key opens a file with no dbabrain and no passphrase;
- a tree's identity is made once, and nothing outside the tool root, nor the secret store itself,
  is ever a path in the tree;
- no answer carries a file's content.
"""

from __future__ import annotations

import json
import os
import shutil

import pytest

pytest.importorskip("pyrage")

from dbabrain.common import sealed_file  # noqa: E402
from dbabrain.lib import sealed_tree as T  # noqa: E402
from dbabrain.lib.secret_text import encrypt_secret_text  # noqa: E402
from dbabrain.lib.vault_file import new_identity  # noqa: E402

PASSPHRASE = "a passphrase for this test only"
CONFIG = b'{"sql_commands": [{"sql_id": 33, "display_name": "the engine"}]}'
BINARY = bytes(range(256)) * 4


@pytest.fixture
def tree(tmp_path):
    """A tool root with a store, a recovery key, and a tree made on it."""
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "encrypted_secret_text.json").write_text(
        json.dumps(encrypt_secret_text({"OTHER": "x"}, PASSPHRASE, iterations=1000)), encoding="utf-8")
    (root / "data" / "sql_commands.json").write_bytes(CONFIG)
    (root / "assets" / "tasks" / "bin").mkdir(parents=True)
    (root / "assets" / "tasks" / "bin" / "tool").write_bytes(BINARY)
    os.chmod(root / "assets" / "tasks" / "bin" / "tool", 0o750)
    recovery_identity, recovery = new_identity()
    made = sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [recovery]},
                           data_dir=root / "data", store_key=PASSPHRASE)
    return {"root": root, "recovery_identity": recovery_identity, "made": made}


def _run(tree, **request):
    return sealed_file.run({"root": str(tree["root"]), **request}, data_dir=tree["root"] / "data",
                           store_key=PASSPHRASE)


def test_a_file_and_a_binary_come_back_whole_with_their_mode(tree, tmp_path):
    for path in ("data/sql_commands.json", "assets/tasks/bin/tool"):
        sealed = _run(tree, action="seal", path=path)
        assert sealed["recipients"] == 2 and sealed["sealed_path"].endswith(T.SUFFIX)
    out = tmp_path / "opened" / "tool"
    opened = _run(tree, action="open", path="assets/tasks/bin/tool", out=str(out))
    assert out.read_bytes() == BINARY and opened["size_bytes"] == len(BINARY)
    if os.name == "posix":
        assert out.stat().st_mode & 0o777 == 0o750
    assert _run(tree, action="check", path="data/sql_commands.json")["size_bytes"] == len(CONFIG)


def test_the_sealed_file_holds_nothing_readable(tree):
    _run(tree, action="seal", path="data/sql_commands.json")
    blob = (tree["root"] / "sealed" / "data" / "sql_commands.json.age").read_bytes()
    assert blob.startswith(b"age-encryption.org/v1") and b"the engine" not in blob and b"sql_id" not in blob


def test_sealing_needs_no_passphrase_only_the_public_halves(tree):
    answer = sealed_file.run({"action": "seal", "root": str(tree["root"]), "path": "data/sql_commands.json"},
                             data_dir=tree["root"] / "data", store_key="")
    assert answer["sha256"] and "the engine" not in json.dumps(answer)


def test_the_recovery_key_opens_a_file_without_dbabrain_or_the_passphrase(tree):
    _run(tree, action="seal", path="data/sql_commands.json")
    blob = (tree["root"] / "sealed" / "data" / "sql_commands.json.age").read_bytes()
    data, header = T.open_sealed(blob, tree["recovery_identity"], relative="data/sql_commands.json")
    assert data == CONFIG and header["path"] == "data/sql_commands.json"


def test_a_sealed_file_moved_to_another_name_is_refused(tree):
    _run(tree, action="seal", path="data/sql_commands.json")
    sealed_dir = tree["root"] / "sealed" / "data"
    shutil.copy(sealed_dir / "sql_commands.json.age", sealed_dir / "users.json.age")
    with pytest.raises(T.SealedTreeError, match="never read as this one"):
        _run(tree, action="check", path="data/users.json")


def test_a_changed_sealed_file_does_not_open(tree):
    _run(tree, action="seal", path="data/sql_commands.json")
    sealed = tree["root"] / "sealed" / "data" / "sql_commands.json.age"
    blob = bytearray(sealed.read_bytes())
    blob[-5] ^= 0xFF
    sealed.write_bytes(bytes(blob))
    with pytest.raises(T.SealedTreeError, match="does not open"):
        _run(tree, action="check", path="data/sql_commands.json")


def test_a_tree_is_made_once_and_its_identity_is_in_the_store_never_the_manifest(tree):
    manifest = json.loads((tree["root"] / "sealed" / "sealed_tree.json").read_text(encoding="utf-8"))
    assert manifest["identity_ref"] == "WORKER_DATA_AGE_IDENTITY" and "AGE-SECRET-KEY" not in json.dumps(manifest)
    assert "AGE-SECRET-KEY" not in json.dumps(tree["made"])
    with pytest.raises(T.SealedTreeError, match="made once"):
        _run(tree, action="init", recovery_recipients=manifest["recovery_recipients"])


def test_a_tree_without_a_recovery_key_is_not_made(tmp_path):
    (tmp_path / "data").mkdir()
    with pytest.raises(T.SealedTreeError, match="recovery_recipients"):
        sealed_file.run({"action": "init", "root": str(tmp_path)}, data_dir=tmp_path / "data", store_key=PASSPHRASE)
    assert not (tmp_path / "sealed").exists()


@pytest.mark.parametrize("path, said", [
    ("../outside.json", "no . or .."), ("/etc/passwd", "inside the tool root"), ("C:/x.json", "inside the tool root"),
    ("data\\x.json", "inside the tool root"), ("data/encrypted_secret_text.json", "is not sealed"),
    ("logs/app.log", "is not sealed")])
def test_only_a_file_of_the_tree_is_a_path_in_it(tree, path, said):
    with pytest.raises(T.SealedTreeError, match=said):
        _run(tree, action="seal", path=path)


def test_what_a_worker_seals_is_its_configuration_its_scripts_and_what_must_outlive_a_restart():
    for path in ("config.json", "data/db_instances.json", "assets/tasks/33/run.sql", "assets/tasks/engine/main.py",
                 "runtime/instance_bundles/LAB/server/logins.json", "runtime/evidence/run.json"):
        assert T.in_scope(path), path
        assert T.clear_relative(T.sealed_relative(path)) == path
    for path in ("data/encrypted_secret_text.json", "logs/jobs.log", "runtime/reports/index.html", "dbabrain/x.py"):
        assert not T.in_scope(path), path


def test_a_request_names_its_root_in_full_and_an_action(tmp_path):
    with pytest.raises(T.SealedTreeError, match="'action' is one of"):
        sealed_file.run({"root": str(tmp_path)}, data_dir=tmp_path, store_key="")
    with pytest.raises(T.SealedTreeError, match="not a full path"):
        sealed_file.run({"action": "seal", "root": "relative/root", "path": "config.json"}, data_dir=tmp_path,
                        store_key="")
    with pytest.raises(T.SealedTreeError, match="no sealed tree"):
        sealed_file.run({"action": "seal", "root": str(tmp_path), "path": "config.json"}, data_dir=tmp_path,
                        store_key="")
