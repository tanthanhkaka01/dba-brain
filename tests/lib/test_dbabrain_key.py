"""A dbabrain key decides whether a node may be linked to dbabrain.dev (1.0.0, plan K2; 2.3).

1.0.0's key decided reports and backups; since 2.3 the node's registration certificate does
(``tests/lib/test_a_node_certificate_opens_the_premium_features.py``) and the key decides only the link
(``LINK_FEATURE`` - ``dbabrain mcp connect``): a premium feature asked of the key is refused, naming the
certificate. What these tests proved of the key's term they prove of the link.

Getting this wrong either way is costly: a forged or changed key that is read as valid gives away
what the key is for, and a valid key read as ended stops a node from linking. So the tests hold the
signature (one changed character is refused), the term the operator set (warnings 14/7/3/1, then the link
stops at the key's end - the 3-day grace ended in 2.3, the operator 2026-12-17: *no exceptions, no fallback*), and
the format shared with the Worker:
``tests/fixtures/dbabrain_key_vector.json`` was signed by ``connector/worker/src/key-token.ts`` and is
read here byte for byte.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from dbabrain.lib import dbabrain_key as dk

VECTOR = json.loads((Path(__file__).parent.parent / "fixtures" / "dbabrain_key_vector.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 11, 21, tzinfo=timezone.utc)
#: The address a test key names as its dbabrain.dev (``srv``, 2.3) - any https origin; never a default of the code.
SERVER = "https://dbabrain-dev.example"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Signer:
    """What the Worker does, done here - so a test can make any key it needs."""

    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        self.x = b64(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
        self.skid = dk.skid_of(self.x)
        self.keys = {self.skid: self.x}

    def token(self, *, days: float = 14, issued: datetime = NOW, **fields) -> str:
        payload = {"v": 1, "kid": "k-1", "sub": "a@example.com", "plan": "free",
                   "features": list(dk.FEATURES), "iat": int(issued.timestamp()),
                   "exp": int((issued + timedelta(days=days)).timestamp()), "node": "n", "skid": self.skid,
                   "srv": SERVER}
        payload.update(fields)
        body = f"{dk.PREFIX}.{b64(json.dumps(payload).encode())}"
        return f"{body}.{b64(self.private.sign(body.encode()))}"


@pytest.fixture
def signer() -> Signer:
    return Signer()


def test_the_workers_vector_reads_here_as_it_was_signed():
    key = dk.parse_key(VECTOR["token"], public_keys={VECTOR["skid"]: VECTOR["public_x"]})

    assert key.email == VECTOR["payload"]["sub"]
    assert key.kid == VECTOR["payload"]["kid"]
    assert key.features == tuple(VECTOR["payload"]["features"])
    assert key.expires_at - key.issued_at == timedelta(days=14)
    # 2.3 (plan 0b.15): the Worker's key names its own address, signed - what `mcp connect` links to.
    assert key.server == VECTOR["payload"]["srv"] == dk.link_server(key)


def test_the_features_are_the_ones_the_worker_hands_out():
    assert list(dk.FEATURES) == VECTOR["payload"]["features"]


def test_a_skid_is_the_hash_of_its_public_key():
    assert dk.skid_of(VECTOR["public_x"]) == VECTOR["skid"]


def test_one_changed_character_in_the_payload_is_refused():
    prefix, body, signature = VECTOR["token"].split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["exp"] += 365 * 86400
    forged = f"{prefix}.{b64(json.dumps(payload).encode())}.{signature}"

    with pytest.raises(dk.KeyInvalid, match="signature does not match"):
        dk.parse_key(forged, public_keys={VECTOR["skid"]: VECTOR["public_x"]})


def test_a_key_signed_by_an_unknown_signing_key_is_refused_by_name(signer):
    with pytest.raises(dk.KeyInvalid, match="does not know"):
        dk.parse_key(signer.token(), public_keys={})


def test_a_public_key_listed_under_another_skid_is_not_trusted(signer):
    other = Signer()
    token = other.token()

    with pytest.raises(dk.KeyInvalid, match="does not know"):
        dk.parse_key(token, public_keys={other.skid: signer.x})


@pytest.mark.parametrize("text", ["", "abc", "dbbk1.x.y", "dbbk2.e30.AA", "Bearer dbbk1.a.b"])
def test_anything_that_is_not_a_key_says_so(text):
    with pytest.raises(dk.KeyInvalid):
        dk.parse_key(text, public_keys={})


def test_no_key_and_a_bad_key_are_two_states():
    assert dk.standing(None, now=NOW).state == "none"
    assert dk.standing("nonsense", now=NOW, public_keys={}).state == "invalid"


def test_the_term_ends_at_its_end_with_no_grace(signer):
    token = signer.token()

    def state(days):
        return dk.standing(token, now=NOW + timedelta(days=days), public_keys=signer.keys).state

    assert state(13.9) == "active"
    assert state(14) == "ended"
    assert state(16.9) == "ended"


@pytest.mark.parametrize(("day", "due"), [(0, None), (6.5, None), (7.5, 7), (11.5, 3), (13.2, 1), (13.99, 1)])
def test_a_14_day_key_is_warned_at_7_3_and_1_days_left_never_on_its_first_day(signer, day, due):
    s = dk.standing(signer.token(), now=NOW + timedelta(days=day), public_keys=signer.keys)

    assert s.warning_due == due


@pytest.mark.parametrize(("left", "due"), [(20, None), (14, 14), (6, 7), (2.5, 3), (0.5, 1)])
def test_a_longer_key_is_warned_at_14_7_3_and_1_days_left(signer, left, due):
    token = signer.token(days=365)

    s = dk.standing(token, now=NOW + timedelta(days=365 - left), public_keys=signer.keys)

    assert s.warning_due == due


def test_a_years_key_warns_nothing_until_its_last_two_weeks(signer):
    token = signer.token(days=365)

    assert dk.standing(token, now=NOW + timedelta(days=300), public_keys=signer.keys).warning_due is None
    assert dk.standing(token, now=NOW + timedelta(days=352), public_keys=signer.keys).warning_due == 14


def test_the_link_refusal_names_the_link_not_the_mcp_tools():
    # 2.1.0 said "the MCP server (local and the dbabrain.dev connector) needs a dbabrain key" - a new install read it as
    # every MCP tool, while the read-only tools of `mcp serve` answer with no key (ORD 535 B6). 2.3: the key's one
    # door is the link, and it is named as that.
    said = dk.may_run(dk.standing(None, now=NOW), dk.LINK_FEATURE).sentence

    assert "MCP server" not in said
    assert said.startswith("linking this node to dbabrain.dev (`dbabrain mcp connect`) needs a dbabrain key")
    assert "dbabrain key-request" in said


def test_without_a_key_metrics_run_and_the_node_is_not_linked():
    none = dk.standing(None, now=NOW)

    assert dk.may_run(none, "metrics").allowed
    assert dk.may_run(none, "alerts").allowed
    assert dk.may_run(none, "sql_tasks").allowed
    assert not dk.may_run(none, dk.LINK_FEATURE).allowed


def test_the_key_answers_no_premium_feature_and_names_the_certificate(signer):
    # 2.3 (the operator, 2026-12-17): *a node not registered does not run them at all* - whatever key it holds.
    for standing in (dk.standing(None, now=NOW), dk.standing(signer.token(), now=NOW, public_keys=signer.keys)):
        for feature in dk.FEATURES:
            decision = dk.may_run(standing, feature)
            assert not decision.allowed and "registration certificate, not a dbabrain key" in decision.sentence
            assert "dbabrain mcp register" in decision.sentence


@pytest.mark.parametrize("days", [14, 15, 18])
def test_from_the_keys_end_the_link_stops(signer, days):
    s = dk.standing(signer.token(), now=NOW + timedelta(days=days), public_keys=signer.keys)

    decision = dk.may_run(s, dk.LINK_FEATURE)
    assert not decision.allowed and decision.level == "critical" and "stopped" in decision.sentence
    assert "dbabrain key-renew" in decision.sentence


def test_a_revocation_heard_online_ends_the_key_at_once(signer):
    s = dk.standing(signer.token(), now=NOW, online={"kid": "k-1", "state": "revoked"}, public_keys=signer.keys)

    assert s.state == "revoked"
    assert not dk.may_run(s, dk.LINK_FEATURE).allowed


def test_an_online_answer_about_another_key_changes_nothing(signer):
    s = dk.standing(signer.token(), now=NOW, online={"kid": "an-older-key", "state": "replaced"}, public_keys=signer.keys)

    assert s.state == "active"


def test_a_failed_online_check_is_not_a_revocation(signer):
    s = dk.standing(signer.token(), now=NOW, online=None, public_keys=signer.keys)

    assert s.state == "active" and dk.may_run(s, dk.LINK_FEATURE).allowed


def test_a_link_outside_the_keys_plan_is_refused(signer):
    s = dk.standing(signer.token(features=["reports"]), now=NOW, public_keys=signer.keys)

    assert not dk.may_run(s, dk.LINK_FEATURE).allowed
    assert dk.may_run(dk.standing(signer.token(features=["mcp"]), now=NOW, public_keys=signer.keys),
                      dk.LINK_FEATURE).allowed


def test_the_last_day_is_critical_and_the_days_before_a_warning(signer):
    token = signer.token()

    last = dk.may_run(dk.standing(token, now=NOW + timedelta(days=13.5), public_keys=signer.keys), dk.LINK_FEATURE)
    week = dk.may_run(dk.standing(token, now=NOW + timedelta(days=8), public_keys=signer.keys), dk.LINK_FEATURE)

    assert last.level == "critical"
    assert week.level == "warning"


def test_a_standing_describes_itself_without_the_token(signer):
    token = signer.token()

    described = json.dumps(dk.standing(token, now=NOW, public_keys=signer.keys).describe())

    assert token.split(".")[2] not in described
    assert '"state": "active"' in described
