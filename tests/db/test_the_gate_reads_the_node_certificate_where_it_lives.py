"""The gate reads the node's certificate where it lives - one row of the store - and refuses when it cannot (2.3).

The operator, 2026-12-17: the node's registration certificate is the key to dbabrain's premium features; and *one
place, not two* - until 2.3 the certificate, the node token, the linked account, dbabrain.dev's signed status and the
contact window N were refs of the encrypted secret file while the node_id and the users were in the runtime store.
Now all of it is the store's (``mcp_node_registration``, sealed with the store's passphrase, beside the node_id),
which the master and the worker share. Held here against a real SQLite store: a registered node opens the gate, its
admin switched off in the store closes it at once, a node holding only a dbabrain key stays closed, the old refs of
the secret file open nothing, and a store - or a row - that cannot be opened is a refusal with its reason, never a
pass, and never some other store (a ``data/`` with no ``config.json`` beside it reads none).

The contact window N is dbabrain.dev's, signed into the certificate (plan 0b item 16): the row no longer holds an N of
its own. A row sealed by the code before still holds one - it must still open (it is sealed: nobody can take the field
out by hand), and its N must never be the one used, or an admin's huge N from before would outlive the command that set
it.
"""

from __future__ import annotations

import json
import types
from datetime import timedelta

import pytest

from dbabrain.db import data_keys, mcp_requests
from dbabrain.db import node_certificate as nc
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib import mcp_rights
from dbabrain.lib import node_registration as nr
from dbabrain.lib import secret_text

from tests.lib.test_a_node_certificate_opens_the_premium_features import (
    ADMIN,
    CONTACT_SECONDS,
    NO_CONTACT,
    NOW,
    TOKEN,
    CertSigner,
)
from tests.lib.test_dbabrain_key import Signer as KeySigner

pytestmark = pytest.mark.real_key_gate

PASSPHRASE = "a-throwaway-passphrase-for-this-test-only"


@pytest.fixture
def node(tmp_path, monkeypatch):
    """A linked node: its store holds the node_id, the node token and the account, and the admin, tied to that
    account."""
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    data = tmp_path / "data"
    data.mkdir()
    store = DbaBrainStore(tmp_path / "store.sqlite")
    signer = CertSigner()
    # A link is kept whole: the token, its account and the signed address that binds the node to one key (ORD 577).
    nc.hold(store, key=PASSPHRASE, node_token=TOKEN, account=ADMIN, server_record=signer.record())
    mcp_requests.user_upsert_tied(store, {"user_id": "owner", "level": 100, "roles": [], "grants": [],
                                          "allowed_apps": [], "tunnel_key_seconds": None, "active": True,
                                          "added_by": "owner", "note": "the node's admin"}, ADMIN, by="test")
    monkeypatch.setattr(nr, "SIGNING_PUBLIC_KEYS", signer.keys)
    # gate_here resolves the store from the node's config.json; here it is the test's SQLite store.
    monkeypatch.setattr(nc, "open_store", lambda data_dir, *, key=None: store)
    return types.SimpleNamespace(data=data, store=store, signer=signer)


def _register(node, *, state="active", keyring=True, **certificate) -> None:
    """The certificate (``contact=`` its N, dbabrain.dev's) and dbabrain.dev's signed status about it (made at
    ``NOW``) - in the node's row of the store; its data key in the node's keyring unless ``keyring=False``."""
    node_id = mcp_requests.node_id(node.store)
    text = node.signer.certificate(node_id=node_id, **certificate)
    status = node.signer.status(node_id=node_id, state=state, cert_id=certificate.get("cert_id", "cert-1"))
    if keyring:
        data_keys.keep(node.store, certificate=text, payload=nr.signed_payload(text))
    nc.hold(node.store, key=PASSPHRASE, certificate=text, status=status)


def _gate(node, feature="backup_restore", **kwargs):
    return nc.gate_here(feature, data_dir=node.data, now=kwargs.pop("now", NOW), **kwargs)


def test_a_registered_node_opens_the_gate(node):
    _register(node)

    standing = nc.node_standing(node.data, key=PASSPHRASE, now=NOW, store=node.store)

    assert standing.state == "active"
    assert _gate(node).allowed and _gate(node, "reports").allowed and _gate(node, "mcp").allowed


def _own_levels(node, change) -> None:
    """The node's own ``data/mcp_tool_levels.json``: the shipped table, one thing of it changed."""
    table = {"levels": json.loads(mcp_rights.shipped_path().read_text(encoding="utf-8"))["levels"]}
    change(table)
    (node.data / mcp_rights.FILE_NAME).write_text(json.dumps(table), encoding="utf-8")


@pytest.mark.parametrize("change", [lambda table: table["levels"].update({"read-guid": 50}),
                                    lambda table: table["levels"].update({"run-cmd": 1}),
                                    lambda table: table.update({"admin_level": 1})],
                         ids=["a tool that is not there", "a level lowered", "an admin line of its own"])
def test_the_nodes_own_tool_levels_never_close_the_gate(node, change):
    """The file is about the calls of the MCP tools alone. A version that brought a tool left every node with a file of
    its own one tool short, and its certificate was read as invalid: no backup, no restore, no report."""
    _register(node)
    _own_levels(node, change)
    with pytest.raises(mcp_rights.ToolLevelsError):
        mcp_rights.load_tool_levels(data_dir=node.data)

    assert _gate(node).allowed and _gate(node, "reports").allowed


def test_an_admin_below_the_shipped_admin_level_closes_the_gate_whatever_the_nodes_file_says(node):
    _register(node)
    mcp_requests.user_upsert(node.store, {"user_id": "owner", "level": 99, "roles": [], "grants": [],
                                          "allowed_apps": [], "tunnel_key_seconds": None, "active": True,
                                          "added_by": "owner", "note": "one below"}, by="test")
    _own_levels(node, lambda table: table.update({"admin_level": 1}))

    decision = _gate(node)

    assert not decision.allowed and decision.state == "admin" and "below the admin level 100" in decision.sentence


def test_a_certificate_whose_data_key_the_stores_keyring_does_not_hold_closes_the_gate(node, capsys):
    """2.4.0.1: the keyring is a table of the store (``mcp_node_data_keys``), read on every call like the row."""
    _register(node, keyring=False)

    decision = _gate(node, "backup_restore")

    assert not decision.allowed and decision.state == "no_data_key"
    assert "which this node's keyring does not hold" in decision.sentence


def test_a_node_never_registered_is_refused_and_exits_3_at_the_door(node, capsys):
    decision = _gate(node, "reports")

    assert not decision.allowed and decision.state == "none"
    assert dk.said_at_the_door(decision, app="reports") == dk.EXIT_NEEDS_KEY
    assert "dbabrain mcp register" in capsys.readouterr().err


def test_a_node_holding_only_a_valid_dbabrain_key_is_refused(node, monkeypatch):
    key = KeySigner()
    monkeypatch.setattr(dk, "SIGNING_PUBLIC_KEYS", key.keys)
    secret_text.set_secret_text(node.data, dk.KEY_REF, key.token(issued=NOW), key=PASSPHRASE)

    assert dk.link_gate_here(data_dir=node.data, now=NOW).allowed, "the key still links the node"
    assert not _gate(node, "reports").allowed and not _gate(node).allowed


def test_an_admin_switched_off_in_the_store_closes_the_gate_at_once(node):
    _register(node)
    assert _gate(node).allowed
    mcp_requests.user_upsert(node.store, {"user_id": "owner", "level": 100, "roles": [], "grants": [],
                                          "allowed_apps": [], "tunnel_key_seconds": None, "active": False,
                                          "added_by": "owner", "note": "switched off"}, by="test")

    decision = _gate(node)

    assert not decision.allowed and decision.state == "admin" and "switched off" in decision.sentence


def test_an_expired_certificate_exits_3_at_the_door_naming_when(node, capsys):
    _register(node)
    decision = _gate(node, now=NOW + timedelta(days=15))

    assert dk.said_at_the_door(decision, app="backup_restore") == dk.EXIT_NEEDS_KEY
    assert "expired at 2026-12-31T08:00:00Z" in capsys.readouterr().err


def test_a_revocation_kept_in_the_store_closes_the_gate(node):
    _register(node, state="revoked")

    decision = _gate(node)

    assert not decision.allowed and decision.state == "revoked"


def test_a_plain_file_beside_data_is_not_read_as_dbabrains_word(node):
    # Until 2.3 runtime/node_certificate_status.json was dbabrain.dev's last word; whoever could write a file there
    # could say "active". Now only a signed status kept in the store counts.
    nc.hold(node.store, key=PASSPHRASE,
            certificate=node.signer.certificate(node_id=mcp_requests.node_id(node.store)))  # no signed status kept
    status = node.data.parent / "runtime" / "node_certificate_status.json"
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text('{"cert_id": "cert-1", "state": "active"}', encoding="utf-8")

    decision = _gate(node)

    assert not decision.allowed and decision.state == "contact" and "no signed answer" in decision.sentence


def test_the_contact_window_is_read_from_the_certificate(node):
    _register(node, contact=600)

    assert nc.contact_seconds_here(node.data, key=PASSPHRASE) == 600
    assert _gate(node, now=NOW + timedelta(seconds=600)).allowed
    late = _gate(node, now=NOW + timedelta(seconds=601))
    assert not late.allowed and late.state == "contact"


def test_a_certificate_carrying_no_contact_window_closes_the_gate_naming_register(node):
    _register(node, contact=NO_CONTACT)

    decision = _gate(node)

    assert not decision.allowed and decision.state == "invalid" and "dbabrain mcp register" in decision.sentence
    assert nc.contact_seconds_here(node.data, key=PASSPHRASE) is None, "the watch has no N to ask by"


def test_the_row_holds_no_contact_window_of_its_own(node):
    assert "contact_seconds" not in nc.FIELDS and not hasattr(nc.Held(node_id="x"), "contact_seconds")
    with pytest.raises(ValueError, match="no field contact_seconds"):
        nc.hold(node.store, key=PASSPHRASE, contact_seconds="999999")


def test_a_row_sealed_with_the_old_contact_window_still_opens_and_its_n_is_never_used(node):
    # A row the code before wrote holds the admin's N in its envelope - here a huge one. It must open (refusing it would
    # stop a registered node), and N must be the certificate's: the admin's huge N opens nothing past it.
    _register(node, contact=600)
    with node.store.connect() as conn:
        row = conn.execute(f"SELECT {nc.ID_COLUMN}, {nc.ENVELOPE_COLUMN} FROM {nc.TABLE} "
                           "WHERE retired_at IS NULL").fetchone()
        opened = secret_text.decrypt_secret_text(json.loads(row[nc.ENVELOPE_COLUMN]), PASSPHRASE)
        sealed = json.dumps(secret_text.encrypt_secret_text({**opened, "contact_seconds": "999999"}, PASSPHRASE))
        conn.execute(f"UPDATE {nc.TABLE} SET {nc.ENVELOPE_COLUMN} = ? WHERE {nc.ID_COLUMN} = ?",
                     (sealed, row[nc.ID_COLUMN]))

    held = nc.held(node.store, key=PASSPHRASE)

    assert held.certificate and held.status and "999999" not in held.values().values()
    assert nc.contact_seconds_here(node.data, key=PASSPHRASE) == 600
    late = _gate(node, now=NOW + timedelta(seconds=601))
    assert not late.allowed and late.state == "contact" and "more than the 600 s" in late.sentence

    nc.hold(node.store, key=PASSPHRASE, status=held.status)  # the row's next write - a kept status, say
    with node.store.connect() as conn:
        envelope = conn.execute(f"SELECT {nc.ENVELOPE_COLUMN} FROM {nc.TABLE} WHERE retired_at IS NULL").fetchone()
    assert "contact_seconds" not in secret_text.decrypt_secret_text(json.loads(envelope[nc.ENVELOPE_COLUMN]),
                                                                    PASSPHRASE), "the next write leaves it out"


def test_a_store_that_does_not_open_refuses_with_why_and_no_other_store_is_read(tmp_path, monkeypatch):
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    data = tmp_path / "data"
    data.mkdir()

    assert nc.config_path_of(data) is None, "a data/ with no config.json beside it names no store"
    decision = nc.gate_here("sre", data_dir=data, now=NOW)

    assert not decision.allowed and decision.state == "invalid"
    assert "store did not open" in decision.sentence and "no config.json" in decision.sentence


def test_a_row_that_does_not_open_with_this_passphrase_is_a_reason_not_a_crash(node):
    _register(node)

    standing = nc.node_standing(node.data, key="the-wrong-passphrase", now=NOW, store=node.store)

    assert standing.state == "invalid" and "does not open with this passphrase" in standing.reason


def test_the_refs_of_the_secret_file_the_registration_was_kept_under_until_2_3_open_nothing(node):
    """No fallback (the operator, 2026-12-17): a certificate, a status and N left in the secret file by a node of
    before 2.3 are not read - the store holds no certificate, so the gate says none and names `register`."""
    node_id = mcp_requests.node_id(node.store)
    for ref, value in (("DBABRAIN_MCP_NODE_REGISTRATION", node.signer.certificate(node_id=node_id)),
                       ("DBABRAIN_MCP_NODE_STATUS", node.signer.status(node_id=node_id)),
                       ("DBABRAIN_MCP_CONTACT_SECONDS", str(CONTACT_SECONDS))):
        secret_text.set_secret_text(node.data, ref, value, key=PASSPHRASE)

    decision = _gate(node)

    assert not decision.allowed and decision.state == "none" and "dbabrain mcp register" in decision.sentence
