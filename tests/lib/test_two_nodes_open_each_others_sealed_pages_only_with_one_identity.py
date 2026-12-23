"""Two sealed nodes that share their pages open each other's - only when they seal for one identity.

On a sealed worker every report page and every closed SLA month is sealed where it lies, for the
recipients its tree's manifest names, and opened by the tree's identity - which lives in that node's
secret store and nowhere else (2.0.0, plan S7). Two nodes of one host now share those two folders
(2.7.0.20): the node that schedules builds a page, *either* node's daemon seals it on its next pass,
and the node the proxy sends people to opens it.

So what one node sealed, the other must open. Sealing is not changed for that, and nothing here
weakens it - these tests hold what the code as it is does, because the answer is a decision about
keys that belongs to the operator:

- **one identity for both trees** - what ``sealed-file init`` already gives a second node whose secret
  store is a copy of the first's (it reuses an identity it finds): each opens what either sealed;
- **an identity each, and nothing else** - sealing does its job: the other node's page does not open.
  Worse than "the standby cannot serve": the standby's own sealer takes the holder's fresh pages and
  seals them for itself, and then the *holder* cannot open what it built;
- **an identity each, every page sealed for both** - the manifest lists more than one recipient
  already (the recovery keys); a page sealed for both opens on both.

And one thing is fixed here, because sharing the folder made it possible: two sealers with one pid -
each container's daemon is the same pid - no longer write one temp file.
"""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("pyrage")

from dbabrain.lib import sealed_tree as T  # noqa: E402
from dbabrain.lib.vault_file import new_identity  # noqa: E402

PAGE = b"<html><body>database inventory, built by the node that schedules</body></html>"


@pytest.fixture
def pages(tmp_path):
    """The one folder of report pages both containers mount at ``runtime/reports``."""
    folder = tmp_path / "shared" / "runtime" / "reports"
    folder.mkdir(parents=True)
    return folder


def _page(folder, name="database-inventory.html") -> os.PathLike:
    path = folder / name
    path.write_bytes(PAGE)
    then = time.time() - 60
    os.utime(path, (then, then))
    return path


def _sealed_by(recipients, path) -> None:
    assert T.seal_in_place(path, relative=f"runtime/reports/{path.name}", recipients=recipients) is True
    assert T.file_is_sealed(path)


def _opened_with(identity: str, path) -> bytes:
    return T.open_in_place(path.read_bytes(), identity, name=str(path))[0]


# --------------------------------------------------------------------------- #
# happens: one identity for both trees
# --------------------------------------------------------------------------- #
def test_with_one_identity_each_node_opens_what_the_other_sealed(pages):
    identity, recipient = new_identity()
    path = _page(pages)

    _sealed_by([recipient], path)   # node A's pass

    assert _opened_with(identity, path) == PAGE   # node B serves it


def test_a_page_sealed_by_either_pass_is_never_sealed_twice(pages):
    """Both daemons walk the one folder. The second to come finds an age file and leaves it."""
    _identity, recipient = new_identity()
    path = _page(pages)
    _sealed_by([recipient], path)
    sealed = path.read_bytes()

    assert T.seal_in_place(path, relative="runtime/reports/database-inventory.html", recipients=[recipient]) is False
    assert path.read_bytes() == sealed


# --------------------------------------------------------------------------- #
# must not happen / fails: an identity each
# --------------------------------------------------------------------------- #
def test_with_an_identity_each_the_other_nodes_page_does_not_open(pages):
    """Sealing does what it is for. Nothing falls back to a clear copy and nothing opens anyway."""
    (_a_identity, a_recipient), (b_identity, _b_recipient) = new_identity(), new_identity()
    path = _page(pages)

    _sealed_by([a_recipient], path)

    with pytest.raises(T.SealedTreeError) as refused:
        _opened_with(b_identity, path)
    assert "does not open with the tree's identity" in str(refused.value)
    assert T.file_is_sealed(path), "and it stays sealed"


def test_with_an_identity_each_the_standbys_pass_locks_the_holder_out_of_its_own_pages(pages):
    """Why a shared folder with two identities is not merely "the standby cannot serve": the pass that
    seals runs on *every* node, and whichever reaches a fresh page first seals it for itself. The node
    that built the page - the one the proxy sends everybody to - then cannot open it."""
    (holder_identity, _holder_recipient), (_standby_identity, standby_recipient) = new_identity(), new_identity()
    path = _page(pages)   # built by the holder, still clear

    _sealed_by([standby_recipient], path)   # the standby's pass came first

    with pytest.raises(T.SealedTreeError):
        _opened_with(holder_identity, path)


def test_a_page_sealed_for_both_identities_opens_on_both(pages):
    """The manifest's recipients are a list already - the tree's and its recovery keys. Two nodes whose
    manifests each name the other's recipient seal every page for both."""
    (a_identity, a_recipient), (b_identity, b_recipient) = new_identity(), new_identity()
    path = _page(pages)

    _sealed_by([a_recipient, b_recipient], path)

    assert _opened_with(a_identity, path) == _opened_with(b_identity, path) == PAGE


def test_a_second_tree_made_on_a_copy_of_the_first_nodes_store_has_the_first_nodes_identity(tmp_path):
    """Where "one identity" comes from with no new step: the second node's secret store is the first's
    (a deploy copies it), and ``sealed-file init`` reuses the identity it finds under the ref instead of
    making another. Nothing is copied between hosts for it and no key leaves a store."""
    import json

    from dbabrain.common import sealed_file
    from dbabrain.lib.secret_text import encrypt_secret_text, load_secret_text

    passphrase = "a passphrase for this test only"
    recipients = []
    store = None
    for name in ("node-a", "node-b"):
        root = tmp_path / name
        (root / "data").mkdir(parents=True)
        target = root / "data" / "encrypted_secret_text.json"
        # node-b's store is node-a's, as a deploy leaves it - the identity node-a's init wrote included.
        target.write_text(store or json.dumps(encrypt_secret_text({"OTHER": "x"}, passphrase, iterations=1000)),
                          encoding="utf-8")
        answer = sealed_file.run({"action": "init", "root": str(root), "recovery_recipients": [new_identity()[1]]},
                                 data_dir=root / "data", store_key=passphrase)
        store = target.read_text(encoding="utf-8")
        manifest = T.load_manifest(root / T.TREE_DIR)
        recipients.append((manifest.recipient, load_secret_text(root / "data", key=passphrase)[manifest.identity_ref],
                           answer.get("identity_reused")))

    (a_recipient, a_identity, a_reused), (b_recipient, b_identity, b_reused) = recipients
    assert (a_reused, b_reused) == (False, True)
    assert a_recipient == b_recipient and a_identity == b_identity


# --------------------------------------------------------------------------- #
# two sealers, one folder
# --------------------------------------------------------------------------- #
def test_two_sealers_with_one_pid_never_write_one_temp_file(pages, monkeypatch):
    """Each container's daemon is the same pid, and each seals the one folder. Named by the pid alone,
    their temp files were one file: two passes that took the same page at the same moment wrote it
    together, and the mix of two ciphertexts replaced the page. Every writer's temp file is its own."""
    _identity, recipient = new_identity()
    pyrage, x25519 = T._age()
    written: list[str] = []

    class _Recording:
        @staticmethod
        def encrypt_io(source, out, keys):
            written.append(os.path.basename(out.name))
            return pyrage.encrypt_io(source, out, keys)

    monkeypatch.setattr(os, "getpid", lambda: 7)
    monkeypatch.setattr(T, "_age", lambda: (_Recording, x25519))

    for _container in ("dbabrain", "dbabrain_b"):
        _sealed_by([recipient], _page(pages))   # the same page, clear again, taken by the other container

    assert len(set(written)) == 2, written
    assert all(name.startswith(".database-inventory.html.7.") and name.endswith(".sealing.tmp") for name in written)
    assert all(T.is_transient(f"runtime/reports/{name}") for name in written), "never served, never sealed itself"
    assert [entry.name for entry in pages.iterdir()] == ["database-inventory.html"], "and none is left behind"
