"""A sealed node whose host lost its power, was reset or hung comes back locked, and its disk tells nothing without the passphrase.

The incident of 2026-12-26: the worker's host hung two minutes after a restart and was reset from its hypervisor. The operator asked whether
every file is unreadable then, until the node is started with the right key. It was tried in the lab with a real container on a disk of its
own, copied at the moment of the kill and read byte by byte. These tests walk the same way offline: what a sealed node keeps in memory is
gone at the cut, what lies on its disk stays as it is, and the node starts again from that.

``_cut`` is the power cut. Nothing is asked to stop, no ``finally`` runs for it: the folders in memory are simply no more.
"""

from __future__ import annotations

import json
import os
import shutil

import pytest

pytest.importorskip("pyrage")

from dbabrain.common import sealed_file  # noqa: E402
from dbabrain.jobs import sealed_node, unlock  # noqa: E402
from dbabrain.lib import sealed_tree as T  # noqa: E402
from dbabrain.lib.json_io import atomic_write_text  # noqa: E402
from dbabrain.lib.secret_text import decrypt_secret_text, encrypt_secret_text  # noqa: E402
from dbabrain.lib.vault_file import new_identity  # noqa: E402

PASSPHRASE = "the passphrase of this test alone"
STORE = "data/encrypted_secret_text.json"
INVENTORY = "data/db_instances.json"
TASK = "assets/tasks/33/run.sql"


class _Node:
    """A sealed node on a disk (``root``), with the memory folders of its container and the unlock folder of its host (``run``)."""

    def __init__(self, base):
        self.root, self.run = base / "root", base / "run"
        self.tree, self.data = self.root / "sealed", self.root / "data"
        self.data.mkdir(parents=True)
        (self.root / STORE).write_text(json.dumps(encrypt_secret_text({"DB_PASSWORD": "MARKER-SECRET"}, PASSPHRASE, iterations=1000)), encoding="utf-8")
        sealed_file.run({"action": "init", "root": str(self.root), "recovery_recipients": [new_identity()[1]]}, data_dir=self.data, store_key=PASSPHRASE)
        for name, text in ((INVENTORY, '{"db_instances": [{"note": "MARKER-CONFIG"}]}\n'), (TASK, "SELECT 'MARKER-ASSET'\n")):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text, encoding="utf-8")
        sealed_file.run({"action": "seal-tree", "root": str(self.root)}, data_dir=self.data, store_key=PASSPHRASE)
        self.identity = decrypt_secret_text(json.loads((self.root / STORE).read_text(encoding="utf-8")), PASSPHRASE)["WORKER_DATA_AGE_IDENTITY"]
        self.cut()

    def cut(self) -> None:
        for folder in (*(self.root / name for name in T.CLEAR_FOLDERS), self.run):
            shutil.rmtree(folder, ignore_errors=True)

    def disk(self) -> bytes:
        return b"\n".join(path.read_bytes() for path in sorted(self.root.rglob("*")) if path.is_file())

    def boot(self) -> None:
        """What the daemon does before it waits: the encrypted store, and it alone, where the unlock looks for it."""
        self.run.mkdir(exist_ok=True)
        mounts = "".join(f"tmpfs {self.root / name} tmpfs rw 0 0\n" for name in T.CLEAR_FOLDERS)
        sealed_node.prepare(self.tree, mounts_text=mounts, platform="linux")

    def unlock(self, *passphrases: str) -> list[dict]:
        """The passphrases given one after the other; the states read while it waited. The tree opens after the one that is right."""
        file, seen, left = self.run / "unlock", [], list(passphrases)

        def person(_seconds):
            seen.append({**unlock.read_state(file), "files": self.clear()})
            if not left:
                raise TimeoutError("nobody gave a passphrase")
            file.write_text(left.pop(0), encoding="utf-8")

        key = unlock.wait_for_unlock(file, data_dir=self.data, sleep=person)
        sealed_node.open_into_memory(self.tree, data_dir=self.data, passphrase=key)
        return seen

    def clear(self) -> list[str]:
        return sorted(path.relative_to(self.root).as_posix() for name in T.CLEAR_FOLDERS for path in (self.root / name).rglob("*") if path.is_file())

    def register(self, note: str) -> None:
        document = json.loads((self.root / INVENTORY).read_text(encoding="utf-8"))
        document["db_instances"].append({"note": note})
        atomic_write_text(self.root / INVENTORY, json.dumps(document) + "\n")

    def notes(self) -> list[str]:
        return [row["note"] for row in json.loads((self.root / INVENTORY).read_text(encoding="utf-8"))["db_instances"]]


@pytest.fixture
def node(tmp_path, monkeypatch):
    made = _Node(tmp_path)
    monkeypatch.setenv(T.SEALED_TREE_ENV_VAR, str(made.tree))
    return made


def test_the_disk_of_a_node_cut_while_it_worked_holds_nothing_in_clear(node):
    node.boot(), node.unlock(PASSPHRASE), node.register("MARKER-NEW")
    told = [b"MARKER-CONFIG", b"MARKER-ASSET", b"MARKER-NEW"]
    assert all(word in node.disk() for word in told), "the search finds each of them while they are in memory: it is able to"

    node.cut()

    disk = node.disk()
    for word in (*told, b"MARKER-SECRET", PASSPHRASE.encode(), node.identity.encode()):
        assert word not in disk, word
    assert disk.count(b"age-encryption.org/v1") >= 2, "the files are there, sealed"


def test_it_comes_back_locked_with_its_encrypted_store_alone(node):
    node.boot(), node.unlock(PASSPHRASE), node.cut(), node.boot()

    with pytest.raises(TimeoutError):
        node.unlock()

    assert node.clear() == [STORE]


def test_a_killed_container_that_left_unlocked_in_its_state_says_locked_when_it_starts_again(node):
    """A container killed on a host that lives leaves the host's folder: the state there still says what the dead daemon wrote last."""
    node.boot(), node.unlock(PASSPHRASE)
    for folder in T.CLEAR_FOLDERS:
        shutil.rmtree(node.root / folder, ignore_errors=True)
    assert unlock.read_state(node.run / "unlock")["state"] == "unlocked"

    node.boot()
    [first] = node.unlock(PASSPHRASE)[:1]

    assert (first["state"], first["files"]) == ("locked", [STORE])


def test_a_wrong_passphrase_after_the_cut_opens_nothing_and_the_node_goes_on_waiting(node):
    node.cut(), node.boot()

    waiting, refused = node.unlock("not it", PASSPHRASE)

    assert waiting["reason"] == "waiting for the passphrase"
    assert refused["state"] == "locked" and "does not open the store" in refused["reason"] and refused["files"] == [STORE]


def test_the_right_passphrase_brings_back_every_file_and_what_was_registered_before_the_cut(node):
    node.boot(), node.unlock(PASSPHRASE), node.register("MARKER-NEW"), node.cut(), node.boot()

    node.unlock(PASSPHRASE)

    assert node.notes() == ["MARKER-CONFIG", "MARKER-NEW"]
    assert (node.root / TASK).read_text(encoding="utf-8") == "SELECT 'MARKER-ASSET'\n"


def test_a_cut_between_the_new_sealed_file_and_the_old_one_leaves_the_old_one_whole(node, monkeypatch):
    """The new file is written aside and then takes the old one's name. Cut in between, nobody clears the copy aside away."""
    node.boot(), node.unlock(PASSPHRASE)

    class PowerCut(BaseException):
        pass

    replace, remove = os.replace, os.unlink

    def replaced(source, target, *args, **kwargs):
        if str(target).startswith(str(node.tree)):
            raise PowerCut
        return replace(source, target, *args, **kwargs)

    with monkeypatch.context() as cut:
        cut.setattr(os, "replace", replaced)
        cut.setattr(os, "unlink", lambda path, *a, **k: None if str(path).startswith(str(node.tree)) else remove(path, *a, **k))
        with pytest.raises(PowerCut):
            node.register("MARKER-HALF")
    assert [path for path in node.tree.rglob("*.tmp")], "the copy aside is still there, as after a real cut"

    node.cut(), node.boot(), node.unlock(PASSPHRASE)

    assert node.notes() == ["MARKER-CONFIG"]
    assert not [name for name in node.clear() if name.endswith(".tmp")]
