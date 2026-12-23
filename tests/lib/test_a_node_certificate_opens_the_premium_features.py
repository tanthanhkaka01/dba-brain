"""The node's registration certificate is the key to dbabrain's premium features - and a dbabrain key alone opens none.

The operator, 2026-12-17 (plan ``audits/20261217_plan_mcp_users_levels_grants.md`` 0b, item 10): *the node's key,
with the admin email, is the key that runs the premium features - backup, restore, the report pages*; *a node not
registered does not run them at all*; *dbabrain checks by itself: expired, or no node key yet, and those features do
not run*. Getting it wrong either way costs: a certificate of another node, an old token, a forged one, an admin who
was removed, or one dbabrain.dev revoked, read as valid, gives the features away; a valid one read as absent stops a
schedule of backups. So each way a certificate fails is held here with the reason it is refused by, and the command
that fixes it (``dbabrain mcp register``) is in every refusal - a restore a person asks for included.

2.3 (the operator, 2026-12-17: *the node proves its contact with dbabrain.dev within an encrypted N seconds*): the
certificate's own term is not enough - dbabrain.dev's signed status (``dbbs1``) about this very certificate, ``active``,
signed no more than N seconds ago, must be kept on the node. An answer it cannot read, an unknown state, another
certificate's id or an old answer: each refuses, never read as active (until 2.3 "no answer from dbabrain.dev" was).

N is dbabrain.dev's, signed into the certificate as ``contact_seconds`` (plan 0b item 16, the operator 2026-12-17: *only
usable, never changed or set*) - an admin who could set N could set it so large that the check means nothing. So N is
read from the verified certificate only, and a certificate without it, or with one that is not a whole number of
seconds, 1 or more, is not valid and names ``dbabrain mcp register``: a default there would be the hole again.

2.4.0.1 (the operator, 2026-12-18: *every registered node gets its data key*): a certificate carries a data key wrapped
to the node, and the node keeps it in its keyring at registration. A certificate with none, or with one the keyring does
not hold, opens nothing (``no_data_key``) - read as active, a copy that never took a key would write catalog rows no
registered node can verify. The build the certificate states is recorded by dbabrain.dev and refuses nothing.

The certificate and the status are signed here as the Worker signs them (``connector/worker/src/key-token.ts``,
``signRegistration`` and ``signStatus``).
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
from dbabrain.lib import node_registration as nr
from dbabrain.lib.frame_pass import sha256_hex

from tests.lib.test_dbabrain_key import Signer as KeySigner

NOW = datetime(2026, 12, 17, 8, tzinfo=timezone.utc)
NODE_ID = "11111111-1111-4111-8111-111111111111"
TOKEN = "node-token-1"
ADMIN = "owner@example.com"
ADMIN_LEVEL = 100
#: The contact window dbabrain.dev signs into the tests' certificates (N): an hour.
CONTACT_SECONDS = 3600
#: ``CertSigner.certificate(contact=NO_CONTACT)`` signs a payload with no ``contact_seconds`` - as before 2.3's item 16.
NO_CONTACT = object()
_VECTOR = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "data_key_wrap_vector.json").read_text("utf-8"))
#: The data key the tests' certificates carry - the wrap vector's, so a test that opens it can.
DATA_KEY = {"dkid": _VECTOR["dkid"], "recipient": _VECTOR["recipient"], "wrapped": _VECTOR["wrapped"]}
#: What the tests' keyrings hold: the certificate's data key.
DATA_KEY_IDS = frozenset({DATA_KEY["dkid"]})


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class CertSigner:
    """dbabrain.dev's signing key, made here - so a test can sign any certificate it needs."""

    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        x = _b64(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
        self.skid = dk.skid_of(x)
        self.keys = {self.skid: x}

    def certificate(self, *, node_id: str = NODE_ID, admin: str = ADMIN, token: str = TOKEN, cert_id: str = "cert-1",
                    issued: datetime = NOW, days: float = 14, contact: object = CONTACT_SECONDS,
                    data_key: dict | None = DATA_KEY, data_key_why: str | None = None, build: dict | None = None) -> str:
        """A ``dbbr1`` as the Worker signs it - ``contact`` is its ``contact_seconds`` (N), :data:`NO_CONTACT` none;
        ``data_key`` the key it hands the node (None: none, ``data_key_why`` saying why), ``build`` the build stated."""
        payload = {"v": 1, "node_id": node_id, "admin_account": admin, "node": sha256_hex(token),
                   "registered_at": int(issued.timestamp()), "cert_id": cert_id, "issued_at": int(issued.timestamp()),
                   "valid_until": int((issued + timedelta(days=days)).timestamp()), "tunnel_key_seconds": 1209600,
                   "tunnel_key_max_seconds": 1209600, "skid": self.skid, "build": build, "data_key": data_key}
        if data_key_why is not None:
            payload["data_key_why"] = data_key_why
        if contact is not NO_CONTACT:
            payload["contact_seconds"] = contact
        head = f"{nr.PREFIX}.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"

    def status(self, *, node_id: str | None = NODE_ID, token: str = TOKEN, cert_id: str | None = "cert-1",
               state: str = "active", checked: datetime = NOW, prefix: str = nr.STATUS_PREFIX, **override) -> str:
        """``GET /node/status``'s ``signed`` field: ``dbbs1.<payload>.<signature>``."""
        payload = {"v": 1, "skid": self.skid, "node_id": node_id, "node": sha256_hex(token), "cert_id": cert_id,
                   "state": state, "checked_at": int(checked.timestamp()), **override}
        head = f"{prefix}.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"

    def record(self, *, token: str = TOKEN, server: str = "https://relay.example", **override) -> str:
        """The server record a link answers with (``dbbu1``): the address, for this token - what binds the node to
        this signer and to that address (2.7.0.62, ORD 577)."""
        payload = {"v": 1, "skid": self.skid, "server": server, "node": sha256_hex(token), "issued_at": 1797494400,
                   **override}
        head = f"{nr.SERVER_PREFIX}.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"


ACTIVE_ADMIN = {"user_id": "owner", "account": ADMIN, "active": True, "level": ADMIN_LEVEL}


def registered_node(data, monkeypatch, *, passphrase: str, **certificate) -> CertSigner:
    """``data``'s node linked and registered: what its store holds from dbabrain.dev (``db.node_certificate.Held`` -
    the node token, the linked account, a certificate of this node carrying N, dbabrain.dev's signed status about it) and
    its users - the admin active - as ``db.node_certificate`` reads them (handed in here: the gate's tests are about
    the certificate, not about opening a database; ``tests/db/test_the_gate_reads_the_node_certificate_where_it_lives.py``
    reads a real store). ``signer.held`` is that row - a test changes it as a later write would. ``data`` and
    ``passphrase`` are the callers' node; the row is sealed in a real store only there."""
    from dbabrain.db import node_certificate

    signer = CertSigner()
    monkeypatch.setattr(nr, "SIGNING_PUBLIC_KEYS", signer.keys)
    # The contact proof: dbabrain.dev's signed status about this certificate, made when it was issued (a test that moves
    # its clock past the certificate's N keeps a newer one: keep_status).
    status = signer.status(cert_id=certificate.get("cert_id", "cert-1"), checked=certificate.get("issued", NOW))
    signer.held = {"node_token": TOKEN, "account": ADMIN, "certificate": signer.certificate(**certificate),
                   "status": status, "server_record": signer.record()}
    monkeypatch.setattr(node_certificate, "store_facts", lambda *_a, **_k: {
        "held": node_certificate.Held(node_id=NODE_ID, **signer.held), "users": [ACTIVE_ADMIN],
        "admin_level": ADMIN_LEVEL, "data_key_ids": DATA_KEY_IDS})
    return signer


def keep_status(data, signer: CertSigner, *, passphrase: str, checked: datetime, **status) -> None:
    """dbabrain.dev's signed status, made at ``checked``, kept in the node's row - as ``db.node_certificate``'s
    ``keep_status`` keeps it."""
    signer.held["status"] = signer.status(checked=checked, **status)


@pytest.fixture
def signer() -> CertSigner:
    return CertSigner()


_FRESH = object()


def _standing(signer, certificate=None, *, now=NOW, node_id=NODE_ID, token=TOKEN, linked=ADMIN, users=(ACTIVE_ADMIN,),
              status=_FRESH, public_keys=None, data_key_ids=DATA_KEY_IDS) -> nr.CertificateStanding:
    """The standing as the gate reads it; ``status`` by default dbabrain.dev's ``active`` answer about cert-1 made at
    ``now`` - the contact held - so each test changes only what it is about."""
    text = signer.certificate() if certificate is None else certificate
    return nr.certificate_standing(
        text, node_id=node_id, token_sha256=sha256_hex(token), linked_account=linked,
        admin_why=nr.admin_why(list(users), ADMIN, ADMIN_LEVEL), now=now,
        status=signer.status(checked=now) if status is _FRESH else status, data_key_ids=data_key_ids,
        public_keys=signer.keys if public_keys is None else public_keys)


def _refused(standing: nr.CertificateStanding, feature: str = "backup_restore") -> dk.Decision:
    decision = nr.may_run(standing, feature)
    assert not decision.allowed, standing
    assert "registration certificate" in decision.sentence and "dbabrain mcp register" in decision.sentence
    return decision


# --------------------------------------------------------------------------- opens
def test_a_valid_certificate_of_this_node_and_its_active_admin_opens_every_premium_feature(signer):
    standing = _standing(signer)

    assert standing.state == "active" and "valid until 2026-12-31T08:00:00Z" in standing.reason
    for feature in dk.FEATURES:
        assert nr.may_run(standing, feature).allowed, feature


def test_what_is_not_a_premium_feature_runs_with_no_certificate_at_all(signer):
    none = _standing(signer, "")

    for free in ("metrics", "alerts", "sla", "sql_tasks"):
        assert nr.may_run(none, free).allowed


# --------------------------------------------------------------------------- each refusal, with its reason
def test_no_certificate_refuses_and_is_a_state_not_a_failure(signer):
    decision = _refused(_standing(signer, ""), "reports")

    assert decision.state == "none" and decision.level == "warning"
    assert decision.sentence.startswith("the reports and the console's report pages need this node's registration")


def test_an_expired_certificate_refuses_naming_the_moment_it_expired(signer):
    standing = _standing(signer, now=NOW + timedelta(days=14, seconds=1))

    decision = _refused(standing)
    assert standing.state == "expired" and "expired at 2026-12-31T08:00:00Z" in decision.sentence
    assert decision.level == "critical" and "stopped" in decision.sentence


def test_a_certificate_of_another_node_id_refuses(signer):
    standing = _standing(signer, signer.certificate(node_id="22222222-2222-4222-8222-222222222222"))

    assert standing.state == "another_node" and "not this node's" in _refused(standing).sentence


def test_a_certificate_for_another_node_token_a_relink_refuses(signer):
    standing = _standing(signer, signer.certificate(token="an-older-token"))

    assert standing.state == "another_node" and "another node token" in _refused(standing).sentence


def test_a_certificate_whose_payload_was_changed_refuses(signer):
    head, body, signature = signer.certificate().split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["valid_until"] += 365 * 86400
    forged = f"{head}.{_b64(json.dumps(payload).encode())}.{signature}"

    standing = _standing(signer, forged)

    assert standing.state == "invalid" and "not signed by dbabrain.dev" in _refused(standing).sentence


def test_a_certificate_signed_by_a_key_this_release_does_not_ship_refuses(signer):
    standing = _standing(signer, CertSigner().certificate())

    assert standing.state == "invalid"
    _refused(standing)


@pytest.mark.parametrize("users,why", [
    ((), "no user of the store is tied to that email"),
    (({**ACTIVE_ADMIN, "active": False},), "switched off"),
    (({**ACTIVE_ADMIN, "level": 10},), "below the admin level"),
])
def test_a_certificate_whose_admin_is_no_longer_an_active_admin_refuses(signer, users, why):
    standing = _standing(signer, users=users)

    decision = _refused(standing)
    assert standing.state == "admin" and "not an active admin" in decision.sentence and why in decision.sentence


def test_a_certificate_naming_an_admin_other_than_the_linked_account_refuses(signer):
    standing = _standing(signer, linked="someone-else@example.com")

    assert standing.state == "admin" and "linked for someone-else@example.com" in _refused(standing).sentence


def test_a_certificate_dbabrain_dev_revoked_refuses_from_the_next_check(signer):
    standing = _standing(signer, status=signer.status(state="revoked"))

    assert standing.state == "revoked" and "was revoked" in _refused(standing).sentence


def test_a_certificate_dbabrain_dev_holds_no_registration_of_refuses(signer):
    standing = _standing(signer, status=signer.status(state="none", cert_id=None))

    assert standing.state == "revoked" and "not live on dbabrain.dev" in _refused(standing).sentence


def test_a_certificate_superseded_by_a_newer_registration_refuses(signer):
    standing = _standing(signer, status=signer.status(cert_id="cert-2"))

    assert standing.state == "superseded" and "superseded" in _refused(standing).sentence


def test_an_answer_about_the_certificate_held_before_does_not_confirm_the_one_registered_since(signer):
    # The admin registered again after the last check: the answer was about cert-1, the node now holds cert-2. Until
    # 2.3 that read as active; now the new certificate waits for an answer about itself.
    standing = _standing(signer, signer.certificate(cert_id="cert-2"), status=signer.status(cert_id="cert-1"))

    assert standing.state == "superseded"
    _refused(standing)


def test_dbabrain_devs_word_that_the_certificate_expired_refuses(signer):
    standing = _standing(signer, status=signer.status(state="expired"))

    assert standing.state == "expired"
    _refused(standing)


def test_a_state_this_release_does_not_know_refuses_and_is_never_read_as_active(signer):
    standing = _standing(signer, status=signer.status(state="paused"))

    assert standing.state == "invalid" and "does not know" in _refused(standing).sentence


def test_no_answer_from_dbabrain_dev_kept_refuses(signer):
    # Until 2.3 no answer was "not a revocation" and the certificate opened everything on its own term.
    standing = _standing(signer, status="")

    assert standing.state == "contact" and "no signed answer" in _refused(standing).sentence


def test_an_answer_older_than_the_certificates_contact_window_refuses(signer):
    standing = _standing(signer, status=signer.status(checked=NOW - timedelta(seconds=CONTACT_SECONDS + 1)))

    decision = _refused(standing)
    assert standing.state == "contact" and "more than the 3600 s the certificate allows" in decision.sentence
    assert "contact-set" not in decision.sentence


def test_an_answer_inside_the_contact_window_opens(signer):
    assert _standing(signer, status=signer.status(checked=NOW - timedelta(seconds=CONTACT_SECONDS))).state == "active"


def test_the_contact_window_is_the_one_dbabrain_dev_signed_into_the_certificate(signer):
    # The same answer, 100 s old, against two certificates: the window that decides is the one each carries.
    status = signer.status(checked=NOW - timedelta(seconds=100))

    assert _standing(signer, signer.certificate(contact=200), status=status).state == "active"
    late = _standing(signer, signer.certificate(contact=60), status=status)
    assert late.state == "contact" and "more than the 60 s" in _refused(late).sentence


@pytest.mark.parametrize("contact", [NO_CONTACT, None, 0, -5, 1.5, "3600", True],
                         ids=["none", "null", "zero", "negative", "a fraction", "a string", "a boolean"])
def test_a_certificate_without_a_whole_contact_window_is_not_valid_and_names_register(signer, contact):
    standing = _standing(signer, signer.certificate(contact=contact))

    decision = _refused(standing)
    assert standing.state == "invalid" and "contact window" in decision.sentence
    assert "contact-set" not in decision.sentence


@pytest.mark.parametrize("change, why", [
    (lambda s: s.status(node_id="22222222-2222-4222-8222-222222222222"), "for node_id"),
    (lambda s: s.status(node_id=None), "for node_id"),
    (lambda s: s.status(token="an-older-token"), "another node token"),
    (lambda s: s.status(checked=NOW, checked_at="2026-12-17T08:00:00Z"), "states no moment"),
    (lambda s: CertSigner().status(), "cannot be confirmed"),
    (lambda s: s.status(prefix="dbbr1"), "cannot be confirmed"),
], ids=["another node_id", "no node_id", "another token", "a moment as text", "another key", "a certificate's prefix"])
def test_an_answer_that_is_not_dbabrain_devs_about_this_node_refuses(signer, change, why):
    standing = _standing(signer, status=change(signer))

    assert standing.state == "contact" and why in _refused(standing).sentence


def test_an_answer_changed_after_it_was_signed_refuses(signer):
    head, body, signature = signer.status(state="revoked").split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["state"] = "active"

    standing = _standing(signer, status=f"{head}.{_b64(json.dumps(payload).encode())}.{signature}")

    assert standing.state == "contact" and "cannot be confirmed" in _refused(standing).sentence


def test_the_whole_check_names_why_it_does_not_hold(signer):
    holds = nr.check_registration(signer.certificate(), node_id=NODE_ID, account=ADMIN, node_token=TOKEN,
                                  now=NOW.timestamp(), status=signer.status(), public_keys=signer.keys)
    assert holds["cert_id"] == "cert-1"
    with pytest.raises(nr.RegistrationInvalid, match="no contact window.*dbabrain mcp register"):
        nr.check_registration(signer.certificate(contact=NO_CONTACT), node_id=NODE_ID, account=ADMIN,
                              node_token=TOKEN, now=NOW.timestamp(), status=signer.status(), public_keys=signer.keys)
    with pytest.raises(nr.RegistrationInvalid, match="was revoked"):
        nr.check_registration(signer.certificate(), node_id=NODE_ID, account=ADMIN, node_token=TOKEN,
                              now=NOW.timestamp(), status=signer.status(state="revoked"), public_keys=signer.keys)


# --------------------------------------------------------------------------- the data key (2.4.0.1)
def test_a_certificate_carrying_no_data_key_opens_nothing_and_says_why(signer):
    standing = _standing(signer, signer.certificate(data_key=None, data_key_why="the node sent no data recipient "
                                                                              "(a release before 2.4.0.1)"))

    assert standing.state == "no_data_key"
    assert "carries no data key (the node sent no data recipient" in _refused(standing).sentence


def test_a_certificate_whose_data_key_the_keyring_does_not_hold_opens_nothing(signer):
    standing = _standing(signer, data_key_ids=frozenset({"0123456789abcdef"}))

    assert standing.state == "no_data_key"
    assert f"carries data key {DATA_KEY['dkid']}, which this node's keyring does not hold" in _refused(standing).sentence


def test_no_data_key_is_judged_only_after_the_contact_holds(signer):
    standing = _standing(signer, signer.certificate(data_key=None), status=signer.status(state="revoked"))

    assert standing.state == "revoked"


def test_the_build_a_certificate_states_refuses_nothing(signer):
    """dbabrain.dev records the build (release, changed, unknown_version) - the operator: *record the build only*."""
    stated = {"digest": "e" * 64, "version": "2.90.02"}

    assert _standing(signer, signer.certificate(build=stated)).state == "active"


# --------------------------------------------------------------------------- the key opens nothing
def test_a_valid_dbabrain_key_alone_opens_no_premium_feature():
    key = KeySigner()
    standing = dk.standing(key.token(issued=NOW), now=NOW, public_keys=key.keys)

    assert standing.state == "active"
    for feature in dk.FEATURES:
        decision = dk.may_run(standing, feature)
        assert not decision.allowed and "registration certificate" in decision.sentence, feature
    assert dk.may_run(standing, dk.LINK_FEATURE).allowed, "the key still links the node to dbabrain.dev"


# --------------------------------------------------------------------------- a restore asked for
def test_a_restore_asked_for_without_a_valid_certificate_is_refused_as_any_run(signer):
    # The operator, 2026-12-17: *block it too* - the key's 1.0.0 rule (an asked-for restore went on, CRITICAL) ends.
    for standing in (_standing(signer, ""), _standing(signer, now=NOW + timedelta(days=20))):
        asked = nr.may_run(standing, "backup_restore")

        assert not asked.allowed and "dbabrain mcp register" in asked.sentence and "goes on" not in asked.sentence


# --------------------------------------------------------------------------- the warning's window
def test_the_warning_is_due_only_inside_the_stated_days_before_the_end(signer):
    certificate = signer.certificate()

    assert not nr.warning_due(_standing(signer, certificate, now=NOW + timedelta(days=10)), 3)
    assert nr.warning_due(_standing(signer, certificate, now=NOW + timedelta(days=11.5)), 3)
    assert not nr.warning_due(_standing(signer, certificate, now=NOW + timedelta(days=11.5)), None)
    assert not nr.warning_due(_standing(signer, certificate, now=NOW + timedelta(days=15)), 3), "expired: the gate says"


def test_no_secret_ref_names_the_registration_any_more():
    """The operator, 2026-12-17: *one place, not two* - the registration lives in the store, and nothing reads the
    five refs of the secret file it was kept under until 2.3 (a node linked before relinks)."""
    from dbabrain.mcp import relay

    gone = ("NODE_TOKEN_REF", "NODE_ACCOUNT_REF", "NODE_REGISTRATION_REF", "NODE_STATUS_REF", "CONTACT_SECONDS_REF",
            "NODE_WRITTEN_REFS", "CONTACT_SET")
    assert [name for name in gone if hasattr(nr, name) or hasattr(relay, name)] == []


def test_a_standing_describes_itself_without_the_certificate(signer):
    certificate = signer.certificate()

    described = json.dumps(_standing(signer, certificate).describe())

    assert certificate.split(".")[2] not in described and '"cert_id": "cert-1"' in described
