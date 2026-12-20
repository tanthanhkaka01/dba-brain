"""The node keeps every data key a certificate handed it, and opens each one only with its own identity (2.4.0.1).

The operator, 2026-12-18: *every registered node gets its data key*, wrapped with age. The key signs the catalog facts
a restore acts on (``lib.data_signature``), so getting the keyring wrong costs either way: a key taken without being
held to its dkid, or wrapped to someone else, lets a forged certificate choose the key that signs; a key lost at a
passphrase change or a relink leaves every row it signed unverifiable - a restore then refuses good backups. Held
here against a real SQLite store:

- dbabrain.dev wraps with typage (``age-encryption`` in the Worker) and the node opens with pyrage: the shared vector
  ``tests/fixtures/data_key_wrap_vector.json`` (``connector/worker/test/data-key.test.mts`` holds the Worker's side);
- the identity is made once, sealed with the store's passphrase - never in the clear - and a passphrase change re-seals
  it as a new row, the old one kept retired;
- each key is kept by its dkid with the certificate it came in, and opened again from it after a rotation and after a
  relink; a keyring row whose certificate is not dbabrain.dev's, or not this node's, is refused by name;
- what dbabrain.dev recorded of the node's build is kept once per change.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from dbabrain.db import data_keys as D
from dbabrain.db import mcp_requests
from dbabrain.db import passphrase_rotation as P
from dbabrain.db.store import DbaBrainStore
from dbabrain.db.store_base import SCHEMA_VERSION
from dbabrain.db.store_schema import MCP_TABLES
from dbabrain.lib import node_registration as nr
from dbabrain.lib import vault_file

from tests.lib.test_a_node_certificate_opens_the_premium_features import CertSigner
from tests.mcp.test_a_node_registers_before_anyone_is_added import data_key_for, wrap

VECTOR = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "data_key_wrap_vector.json").read_text("utf-8"))
OLD, NEW = "old pass for the data keys", "new pass for the data keys"


@pytest.fixture
def node(tmp_path, monkeypatch):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    signer = CertSigner()
    monkeypatch.setattr(nr, "SIGNING_PUBLIC_KEYS", signer.keys)
    return store, signer, mcp_requests.node_id(store)


def _rows(store, table):
    with store.connect() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()]


def _certificate(store, signer, node_id, *, cert_id="cert-1", key=None, **changes):
    """A certificate handing ``key`` (fresh when None) wrapped to this node's recipient - and its payload."""
    recipient = D.recipient(store, key=OLD)
    text = signer.certificate(node_id=node_id, cert_id=cert_id, data_key=data_key_for(recipient, key), **changes)
    return text, nr.signed_payload(text)


# --------------------------------------------------------------------------- the vector: typage wraps, pyrage opens
def test_pyrage_opens_the_key_typage_wrapped_to_the_key_its_dkid_names():
    payload = {"data_key": {"dkid": VECTOR["dkid"], "recipient": VECTOR["recipient"], "wrapped": VECTOR["wrapped"]}}

    dkid, key = D.checked_data_key(payload, identity_text=VECTOR["identity"], own_recipient=VECTOR["recipient"])

    assert (dkid, key.hex()) == (VECTOR["dkid"], VECTOR["key_hex"]) and D.dkid_of(key) == dkid


def test_another_identity_does_not_open_the_vector():
    payload = {"data_key": {"dkid": VECTOR["dkid"], "recipient": VECTOR["recipient"], "wrapped": VECTOR["wrapped"]}}

    with pytest.raises(D.DataKeyRefused, match="does not open with this node's identity"):
        D.checked_data_key(payload, identity_text=VECTOR["other_identity"], own_recipient=VECTOR["recipient"])


# --------------------------------------------------------------------------- the identity
def test_the_identity_is_made_once_and_sealed_never_in_the_clear(node):
    store, _signer, node_id = node

    first = D.recipient(store, key=OLD)
    again = D.recipient(store, key=OLD)
    identity, recipient = D.identity(store, key=OLD)

    assert first == again == recipient and vault_file.recipient_of(identity) == recipient
    (row,) = _rows(store, D.IDENTITY_TABLE)
    assert row["node_id"] == node_id and row["recipient"] == recipient and identity not in row[D.ENVELOPE_COLUMN]


def test_an_identity_that_does_not_open_with_this_passphrase_is_said_not_made_again(node):
    store, _signer, _node_id = node
    D.recipient(store, key=OLD)

    with pytest.raises(D.DataKeyRefused, match="does not open with this passphrase"):
        D.recipient(store, key="a stranger's passphrase")
    assert len(_rows(store, D.IDENTITY_TABLE)) == 1


def test_a_node_with_no_identity_yet_is_told_what_makes_it(node):
    store, _signer, _node_id = node

    with pytest.raises(D.DataKeyRefused, match="no data identity yet - `dbabrain mcp register` makes it"):
        D.identity(store, key=OLD)


def test_a_passphrase_change_seals_the_identity_again_and_keeps_the_old_row_retired(node):
    store, _signer, _node_id = node
    recipient = D.recipient(store, key=OLD)
    before = _rows(store, D.IDENTITY_TABLE)

    assert P.plan(store.target, old_passphrase=OLD)[D.IDENTITY_TABLE] == {"active": 1, "retired": 0, "not_opening": []}
    done = P.reseal_all(store.target, old_passphrase=OLD, new_passphrase=NEW, reason="test rotation")

    old, new = _rows(store, D.IDENTITY_TABLE)
    assert done[D.IDENTITY_TABLE] == [{"old_id": old[D.ID_COLUMN], "new_id": new[D.ID_COLUMN]}]
    assert old[D.ENVELOPE_COLUMN] == before[0][D.ENVELOPE_COLUMN] and old["replaced_by"] == new[D.ID_COLUMN]
    assert D.identity(store, key=NEW)[1] == recipient
    with pytest.raises(D.DataKeyRefused, match="does not open"):
        D.identity(store, key=OLD)


# --------------------------------------------------------------------------- the keyring
def test_a_kept_key_opens_again_from_its_certificate_and_the_gate_sees_its_dkid(node):
    store, signer, _node_id = node
    text, payload = _certificate(store, signer, _node_id, key=b"k" * 32)

    dkid = D.keep(store, certificate=text, payload=payload)
    ring = D.load(store, key=OLD, signing_certificate=text)

    assert dkid == D.dkid_of(b"k" * 32) and D.dkids(store) == {dkid}
    assert ring.key(dkid) == b"k" * 32 and ring.signing == dkid
    (row,) = _rows(store, D.KEYS_TABLE)
    assert row["certificate"] == text and b"k" * 32 not in row["certificate"].encode(), "the key is never written"


def test_every_key_stays_usable_after_a_rotation_a_relink_and_a_passphrase_change(node):
    store, signer, node_id = node
    first, first_payload = _certificate(store, signer, node_id, cert_id="cert-1", key=b"1" * 32)
    D.keep(store, certificate=first, payload=first_payload)
    # The certificate rotated, then the node relinked (another token): the old certificate holds for neither now.
    second, second_payload = _certificate(store, signer, node_id, cert_id="cert-2", key=b"2" * 32, token="token-2")
    D.keep(store, certificate=second, payload=second_payload)
    P.reseal_all(store.target, old_passphrase=OLD, new_passphrase=NEW, reason="test rotation")

    ring = D.load(store, key=NEW, signing_certificate=second)

    assert ring.key(D.dkid_of(b"1" * 32)) == b"1" * 32 and ring.key(D.dkid_of(b"2" * 32)) == b"2" * 32
    assert ring.signing == D.dkid_of(b"2" * 32), "only the certificate held now signs"


def test_the_same_certificate_kept_twice_is_one_row_and_another_under_its_dkid_is_refused(node):
    store, signer, node_id = node
    text, payload = _certificate(store, signer, node_id, cert_id="cert-1", key=b"k" * 32)
    D.keep(store, certificate=text, payload=payload)
    D.keep(store, certificate=text, payload=payload)
    other, other_payload = _certificate(store, signer, node_id, cert_id="cert-2", key=b"k" * 32)

    with pytest.raises(D.DataKeyRefused, match="kept under another certificate"):
        D.keep(store, certificate=other, payload=other_payload)
    assert len(_rows(store, D.KEYS_TABLE)) == 1


def test_a_keyring_row_whose_certificate_is_not_dbabrain_devs_is_refused_by_name(node):
    store, signer, node_id = node
    forger = CertSigner()
    text = forger.certificate(node_id=node_id, data_key=data_key_for(D.recipient(store, key=OLD), b"f" * 32))
    D.keep(store, certificate=text, payload=nr.signed_payload(text, public_keys=forger.keys))

    with pytest.raises(D.DataKeyRefused, match=f"keyring row {D.dkid_of(b'f' * 32)}: .*not signed by dbabrain.dev"):
        D.load(store, key=OLD)


def test_a_keyring_row_of_another_node_or_wrapped_to_another_recipient_is_refused(node):
    store, signer, node_id = node
    D.recipient(store, key=OLD)
    stranger = vault_file.new_identity()[1]
    text = signer.certificate(node_id=node_id, data_key=data_key_for(stranger, b"s" * 32))
    D.keep(store, certificate=text, payload=nr.signed_payload(text))

    with pytest.raises(D.DataKeyRefused, match="wrapped to age1.*not this node's"):
        D.load(store, key=OLD)


def test_a_held_certificate_whose_key_the_keyring_does_not_hold_is_refused(node):
    store, signer, node_id = node
    D.recipient(store, key=OLD)
    text, _payload = _certificate(store, signer, node_id, key=b"n" * 32)

    with pytest.raises(D.DataKeyRefused, match="which this node's keyring does not hold"):
        D.load(store, key=OLD, signing_certificate=text)


def test_a_wrapped_key_of_the_wrong_length_is_refused():
    identity, recipient = vault_file.new_identity()
    short = b"s" * 16
    payload = {"data_key": {"dkid": D.dkid_of(short), "recipient": recipient, "wrapped": wrap(short, recipient)}}

    with pytest.raises(D.DataKeyRefused, match="16 bytes, not 32"):
        D.checked_data_key(payload, identity_text=identity, own_recipient=recipient)


# --------------------------------------------------------------------------- the store: new tables, nothing rebuilt
def test_schema_11_adds_its_tables_and_leaves_what_was_there(node):
    store, _signer, node_id = node
    D.recipient(store, key=OLD)
    before = _rows(store, "mcp_node_identity")

    store.initialize()
    store.initialize()

    assert SCHEMA_VERSION >= 11
    assert {D.IDENTITY_TABLE, D.KEYS_TABLE, D.BUILDS_TABLE} <= set(MCP_TABLES)
    assert _rows(store, "mcp_node_identity") == before and before[0]["node_id"] == node_id
    assert len(_rows(store, D.IDENTITY_TABLE)) == 1


# --------------------------------------------------------------------------- the build dbabrain.dev recorded
def test_dbabrain_devs_word_on_the_build_is_kept_once_per_change(node):
    store, _signer, _node_id = node
    word = {"digest": "a" * 64, "version": "2.1.0", "state": "release", "why": None, "differing": []}

    assert D.record_build_answer(store, word, cert_id="cert-1") is True
    assert D.record_build_answer(store, dict(word), cert_id="cert-1") is False
    assert D.record_build_answer(store, {**word, "state": "changed", "differing": ["dbabrain/x.py"]},
                                 cert_id="cert-1") is True

    last = D.last_build_answer(store, "a" * 64)
    assert last["state"] == "changed" and last["differing"] == ["dbabrain/x.py"] and last["cert_id"] == "cert-1"
    assert len(_rows(store, D.BUILDS_TABLE)) == 2


def test_a_build_recorded_as_stated_is_kept_as_no_verdict_yet_and_said_as_stated(node):
    """2.4.0.1: the Worker records a build as stated and the operator's master compares it later - until then the word
    is `stated`, which is not a verdict: the state column holds none, the answer keeps the word."""
    store, _signer, _node_id = node
    word = {"digest": "a" * 64, "version": "2.1.0", "state": "stated",
            "why": "recorded as stated - dbabrain.dev's operator compares it with the published release"}

    assert D.record_build_answer(store, word, cert_id="cert-1") is True

    assert _rows(store, D.BUILDS_TABLE)[0]["state"] is None
    assert D.last_build_answer(store, "a" * 64)["state"] == "stated"


@pytest.mark.parametrize("word", [
    {"digest": "short", "version": "2.1.0", "state": "release"},
    {"digest": "a" * 64, "version": "", "state": "release"},
    {"digest": "a" * 64, "version": "2.1.0", "state": "trusted"},
    {"digest": "a" * 64, "version": "2.1.0", "state": "trusted", "why": "a word this release does not know"},
    {"digest": "a" * 64, "version": "2.1.0", "state": "stated"},
], ids=["not a digest", "no version", "a state no release knows, and no why", "a state no release knows, with a why",
        "stated with no why"])
def test_a_build_word_this_release_does_not_read_is_refused_not_kept(node, word):
    store, _signer, _node_id = node

    with pytest.raises(D.DataKeyRefused, match="not one this release keeps"):
        D.record_build_answer(store, word, cert_id="cert-1")
    assert _rows(store, D.BUILDS_TABLE) == []


def test_the_dkid_is_the_one_the_worker_computes():
    assert D.dkid_of(bytes.fromhex(VECTOR["key_hex"])) == VECTOR["dkid"]
    assert base64.urlsafe_b64decode(VECTOR["wrapped"] + "==").startswith(b"age-encryption.org/v1\n")
