"""dbabrain.dev's address is a record it signs for one node token - never a constant of the code (2.3).

The operator, 2026-12-17 (plan ``audits/20261217_plan_mcp_users_levels_grants.md`` 0b, item 15): until 2.3 the node
called ``lib.dbabrain_key.DEFAULT_SERVER`` - an address in the code, which whoever edits the code (or a request's
``server``) points elsewhere, and the node then sends its token and its users' calls there. Now the key the node links
with names dbabrain.dev's address, signed (``srv``); the link answers with a server record ``dbbu1.<payload>.<sig>``
(``{v, skid, server, node: sha256(token), issued_at}``) which the node keeps and verifies again on every read, so every
later call goes to the one address dbabrain.dev signed for this token. Getting this wrong either way costs: a record
read loosely sends the token to whoever forged it; a good one refused stops the node's link.

Held here: each way a record fails is refused naming the relink, never a default address; and the five signed texts
dbabrain.dev makes (key ``dbbk1``, certificate ``dbbr1``, status ``dbbs1``, pass ``dbbf1``, server record ``dbbu1``)
are signed by the same key - so each must be refused where another is read, or one could stand in for another.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib import frame_pass
from dbabrain.lib import node_registration as nr
from dbabrain.lib.frame_pass import sha256_hex

from tests.lib.test_a_node_certificate_opens_the_premium_features import NODE_ID, TOKEN, CertSigner, _b64

SERVER = "https://dbabrain-dev.example"


def record(signer: CertSigner, *, prefix: str = nr.SERVER_PREFIX, **override) -> str:
    """A server record as the Worker signs it (``connector/worker/src/key-token.ts``): ``<prefix>.<payload>.<sig>``."""
    payload = {"v": 1, "skid": signer.skid, "server": SERVER, "node": sha256_hex(TOKEN), "issued_at": 1797494400,
               **override}
    head = f"{prefix}.{_b64(json.dumps(payload).encode())}"
    return f"{head}.{_b64(signer.private.sign(head.encode()))}"


def signed(signer: CertSigner, prefix: str, payload: dict) -> str:
    head = f"{prefix}.{_b64(json.dumps({**payload, 'skid': signer.skid}).encode())}"
    return f"{head}.{_b64(signer.private.sign(head.encode()))}"


@pytest.fixture
def signer() -> CertSigner:
    return CertSigner()


def _refused(text: str, signer: CertSigner, **kwargs) -> str:
    with pytest.raises(nr.RegistrationInvalid) as raised:
        nr.verify_server_record(text, node_token=kwargs.pop("node_token", TOKEN), public_keys=signer.keys, **kwargs)
    return str(raised.value)


# --------------------------------------------------------------------------- a record that holds
def test_a_record_signed_for_this_token_gives_the_address_it_names(signer):
    payload = nr.verify_server_record(record(signer), node_token=TOKEN, server=SERVER, public_keys=signer.keys)

    assert payload["server"] == SERVER
    assert nr.server_of(record(signer), node_token=TOKEN, public_keys=signer.keys) == SERVER


def test_the_address_comes_back_as_its_origin_whatever_case_the_host_was_written_in(signer):
    text = record(signer, server="https://DBABRAIN-dev.example:8443")

    assert nr.server_of(text, node_token=TOKEN, public_keys=signer.keys) == "https://dbabrain-dev.example:8443"


# --------------------------------------------------------------------------- each way it is refused
@pytest.mark.parametrize("why, make, said", [
    ("none held", lambda s: "", "holds no server record"),
    ("another prefix", lambda s: record(s, prefix="dbbu2"), "no server record"),
    ("not signed by dbabrain.dev", lambda s: record(CertSigner()), "not signed by dbabrain.dev"),
    ("a payload changed after signing", lambda s: record(s).split(".")[0] + "." + _b64(json.dumps(
        {"v": 1, "skid": s.skid, "server": "https://elsewhere.example", "node": sha256_hex(TOKEN),
         "issued_at": 1}).encode()) + "." + record(s).split(".")[2], "not signed by dbabrain.dev"),
    ("another version", lambda s: record(s, v=2), "not one this release reads"),
    ("no moment it was made", lambda s: record(s, issued_at="yesterday"), "states no moment"),
    ("another node token", lambda s: record(s, node=sha256_hex("another-token")), "another node token"),
    ("plain http", lambda s: record(s, server="http://dbabrain-dev.example"), "no https origin"),
    ("a path after the host", lambda s: record(s, server="https://dbabrain-dev.example/x"), "no https origin"),
    ("credentials in it", lambda s: record(s, server="https://me@dbabrain-dev.example"), "no https origin"),
    ("no address", lambda s: record(s, server=""), "no https origin"),
])
def test_a_record_that_does_not_hold_is_refused_naming_the_relink(signer, why, make, said):
    reason = _refused(make(signer), signer)

    assert said in reason and "dbabrain mcp connect --relink" in reason, why


def test_a_record_naming_another_address_than_the_one_called_is_refused(signer):
    reason = _refused(record(signer), signer, server="https://other.example")

    assert "names https://dbabrain-dev.example" in reason and "called https://other.example" in reason


def test_a_record_is_refused_once_the_node_holds_no_token(signer):
    assert "another node token" in _refused(record(signer), signer, node_token="")


# --------------------------------------------------------------------------- one signed text never stands for another
def _all_five(signer: CertSigner) -> dict[str, str]:
    """One text of each kind dbabrain.dev signs, each signed by the same key, each with every field the others read."""
    common = {"v": 1, "node": sha256_hex(TOKEN), "node_id": NODE_ID, "server": SERVER, "issued_at": 1797494400,
              "iat": 1797494400, "exp": 1797498000, "kid": "k", "email": "a@example.com", "features": [],
              "state": "active", "checked_at": 1797494400, "cert_id": "c", "admin_account": "a@example.com",
              "valid_until": 1797498000, "srv": SERVER, "id": "f", "body": sha256_hex(""), "user": "a@example.com",
              "account": "a@example.com"}
    return {prefix: signed(signer, prefix, common) for prefix in (
        dk.PREFIX, nr.PREFIX, nr.STATUS_PREFIX, frame_pass.PREFIX, nr.SERVER_PREFIX)}


def test_the_five_prefixes_are_five(signer):
    assert len(set(_all_five(signer))) == 5 and nr.SERVER_PREFIX == "dbbu1"


def test_only_a_server_record_is_read_as_one(signer):
    texts = _all_five(signer)
    for prefix, text in texts.items():
        if prefix == nr.SERVER_PREFIX:
            assert nr.server_of(text, node_token=TOKEN, public_keys=signer.keys) == SERVER
        else:
            assert "no server record" in _refused(text, signer), prefix


def test_a_server_record_is_read_as_no_other_signed_text(signer):
    text = _all_five(signer)[nr.SERVER_PREFIX]

    with pytest.raises(dk.KeyInvalid):
        dk.parse_key(text, public_keys=signer.keys)
    with pytest.raises(nr.RegistrationInvalid, match="no registration certificate"):
        nr.signed_payload(text, public_keys=signer.keys)
    with pytest.raises(nr.RegistrationInvalid, match="no signed status"):
        nr.signed_status(text, public_keys=signer.keys)
    with pytest.raises(frame_pass.PassRefused, match="no pass"):
        frame_pass.check_pass({"id": "f", "body": "", "pass": text, "headers": {"x-dbabrain-user": "a@example.com"}},
                              node_token=TOKEN, account="a@example.com", now=1797494500,
                              seen=frame_pass.SeenIds(), node_id=NODE_ID, clock_slack_seconds=0, server=SERVER,
                              public_keys=signer.keys)


# --------------------------------------------------------------------------- the key names the address
def test_a_key_without_an_address_links_nothing_and_says_to_get_a_new_key():
    from tests.lib.test_dbabrain_key import NOW, Signer

    key_signer = Signer()
    token = key_signer.token(issued=NOW)
    payload = json.loads(dk._unb64(token.split(".")[1]))
    del payload["srv"]
    head = f"{dk.PREFIX}.{_b64(json.dumps(payload).encode())}"
    old = f"{head}.{_b64(key_signer.private.sign(head.encode()))}"

    parsed = dk.parse_key(old, public_keys=key_signer.keys)
    with pytest.raises(dk.KeyInvalid, match="key-request"):
        dk.link_server(parsed)
    decision = dk.may_run(dk.standing(old, now=NOW, public_keys=key_signer.keys), dk.LINK_FEATURE)
    assert not decision.allowed and "dbabrain key-request" in decision.sentence


def test_a_key_naming_no_https_origin_cannot_be_read():
    from tests.lib.test_dbabrain_key import NOW, Signer

    key_signer = Signer()
    token = key_signer.token(issued=NOW)
    payload = {**json.loads(dk._unb64(token.split(".")[1])), "srv": "http://plain.example"}
    head = f"{dk.PREFIX}.{_b64(json.dumps(payload).encode())}"

    with pytest.raises(dk.KeyInvalid):
        dk.parse_key(f"{head}.{_b64(key_signer.private.sign(head.encode()))}", public_keys=key_signer.keys)


def test_the_code_names_no_address_of_dbabrain_dev():
    assert not hasattr(dk, "DEFAULT_SERVER")
