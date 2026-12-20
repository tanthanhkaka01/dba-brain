"""A data signature covers one fact of one kind on one node - and a reader is told exactly why one does not hold.

The operator, 2026-12-18 (2.4.0.1, layer 2): the catalog facts a restore acts on are signed with the data key
dbabrain.dev handed the node in its certificate. A signature read too loosely lets a row changed by hand, copied from
another node or written by a copy that never registered pass as the node's own; a verdict that says only "bad" leaves
the reader guessing which of those it was. So each verdict is held here with what makes it: ``ok``, ``unsigned``,
``mis_signed``, ``unknown_key`` and ``refused_at_migration`` - the last said first, whatever signature the row carries
now (Q3: *a row refused at the migration is refused for ever*).
"""

from __future__ import annotations

import pytest

from dbabrain.lib import data_signature as S

NODE = "11111111-1111-4111-8111-111111111111"
KEY = bytes(range(32))
DKID = "0123456789abcdef"
KEYS = {DKID: KEY}
FIELDS = {"file_id": "42", "row_hash": "ab" * 32, "checksum": None}


def _signed(**changes) -> str:
    return S.sign(changes.pop("kind", "backup_file"), changes.pop("node_id", NODE), changes.pop("fields", FIELDS),
                  dkid=changes.pop("dkid", DKID), key=changes.pop("key", KEY))


def _verify(signature, **changes) -> S.Verdict:
    return S.verify(signature, changes.pop("kind", "backup_file"), changes.pop("node_id", NODE),
                    changes.pop("fields", FIELDS), keys=changes.pop("keys", KEYS), **changes)


def test_a_fact_signed_with_a_key_of_the_keyring_is_ok():
    verdict = _verify(_signed())

    assert verdict.ok and verdict.state == "ok" and verdict.dkid == DKID
    assert _signed().startswith(f"dbbd1.{DKID}.")


def test_the_message_is_the_kind_the_node_and_the_fields_sorted_without_spaces():
    assert S.message("backup_file", NODE, {"b": "2", "a": None, "é": "x"}) == (
        f'dbbd1\nbackup_file\n{NODE}\n{{"a":null,"b":"2","é":"x"}}'.encode("utf-8"))


def test_the_order_the_writer_gave_the_fields_in_changes_nothing():
    assert _verify(_signed(), fields=dict(reversed(list(FIELDS.items())))).ok


def test_no_signature_is_unsigned():
    for nothing in (None, "", "  "):
        assert _verify(nothing).state == "unsigned"


@pytest.mark.parametrize("change", [
    {"fields": {**FIELDS, "file_id": "43"}},
    {"fields": {**FIELDS, "checksum": ""}},
    {"fields": {k: v for k, v in FIELDS.items() if k != "checksum"}},
    {"node_id": "22222222-2222-4222-8222-222222222222"},
    {"kind": "offload"},
], ids=["a field changed", "null made empty", "a field taken out", "another node", "another kind"])
def test_a_fact_changed_after_it_was_signed_or_read_elsewhere_is_mis_signed(change):
    verdict = _verify(_signed(), **change)

    assert verdict.state == "mis_signed" and verdict.dkid == DKID


@pytest.mark.parametrize("signature", [
    "dbbd1.0123456789abcdef", "dbbr1.0123456789abcdef." + "A" * 43, "dbbd1.0123456789ABCDEF." + "A" * 43,
    "dbbd1.0123456789abcdef." + "A" * 42, "dbbd1.0123456789abcdef." + "A" * 42 + "=",
], ids=["no mac", "another prefix", "an upper-case dkid", "a short mac", "a padded mac"])
def test_a_signature_that_is_not_one_is_mis_signed(signature):
    verdict = _verify(signature)

    assert verdict.state == "mis_signed" and "not a dbbd1 signature" in verdict.reason


def test_a_key_the_keyring_does_not_hold_is_named():
    verdict = _verify(_signed(dkid="fedcba9876543210"))

    assert verdict.state == "unknown_key" and "fedcba9876543210" in verdict.reason


def test_the_right_dkid_with_another_key_is_mis_signed():
    assert _verify(_signed(key=bytes(32))).state == "mis_signed"


def test_a_row_refused_at_the_migration_stays_refused_whatever_it_carries_now():
    for signature in (_signed(), None, "rubbish"):
        verdict = _verify(signature, refused_at_migration="its row_hash does not follow the chain")

        assert verdict.state == "refused_at_migration" and "does not follow the chain" in verdict.reason


@pytest.mark.parametrize("call, why", [
    (lambda: _signed(kind="metric_sample"), "no signed fact is called 'metric_sample'"),
    (lambda: _signed(node_id=" "), "no node_id given"),
    (lambda: _signed(fields={}), "covers its fields - none given"),
    (lambda: _signed(fields={"file_id": 42}), "file_id is int: every value is signed as text or null"),
    (lambda: _signed(dkid="0123"), "not 16 lower-case hexadecimal"),
    (lambda: _signed(key=b"short"), "a data key is 32 bytes"),
    (lambda: _verify(None, fields={"size": 1.5}), "size is float"),
], ids=["an unknown kind", "no node", "no fields", "a number", "a short dkid", "a short key", "verify: a number"])
def test_a_fact_that_cannot_be_put_into_a_message_is_refused_by_name(call, why):
    with pytest.raises(S.SignatureRefused, match=why):
        call()


def test_every_kind_the_plan_names_can_be_signed_and_verified():
    for kind in S.KINDS:
        assert _verify(_signed(kind=kind), kind=kind).ok, kind
    assert set(S.VERDICTS) == {"ok", "unsigned", "mis_signed", "unknown_key", "refused_at_migration"}
