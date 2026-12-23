"""A signed MCP call is exactly the call that was signed - its bytes, its arguments, its user, node, tool and time.

The operator, 2026-12-14 (translated): *Cloudflare never knows the key; the node checks the request against the public key
and refuses it otherwise, like a blockchain*. dbabrain.dev carries every signed call and may be taken by somebody else, so
it is the attacker of this file: it holds valid signed calls, and tries to make another call ride one of them - the JSON
written another way, a key stated twice so two readers see two calls, ``1`` where ``true`` was signed, a deadline or a node
changed around the signature. Every such call must be refused, by the word its request row keeps. The other risk is the
key itself: a private key pasted where the public one goes must be refused without its value reaching any message, for a
message is logged, stored and sent to Telegram.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.lib import signed_intent as S

NOW = datetime(2026, 12, 22, 3, 0, 0, tzinfo=timezone.utc)
ARGUMENTS = {"request": {"server_id": "SQL-A", "commit": True, "timeout_seconds": 60, "note": "Tr\u00ed"}}
PRIVATE, PUBLIC = S.new_key_pair()


def _signed(private_key=PRIVATE, **change):
    return S.sign_call(private_key, **{"signer_id": "lan", "node_id": "node-1", "deadline": NOW + timedelta(seconds=60),
                                       "nonce": 1766372400000000, "tool": "run-sql-write", "arguments": ARGUMENTS,
                                       **change})


def _payload(**change):
    return {**json.loads(_signed()["payload"]), **change}


def _signed_text(payload):
    """``payload`` - text, or an object to write - truly signed: what a client of its own making could send."""
    text = payload if isinstance(payload, str) else json.dumps(payload)
    signature = S._private(PRIVATE).sign(text.encode("utf-8")).signature
    return {"standard": S.STANDARD, "payload": text, "public_key": PUBLIC,
            "signature": S.KEY_PREFIX + S.b58encode(signature)}


def _refused(value, verdict, says=None):
    with pytest.raises(S.SignatureRefused, match=says) as refused:
        S.opened(value)
    assert refused.value.verdict == verdict, str(refused.value)
    return str(refused.value)


def _checked(call, **change):
    S.check_call(call, **{"user_id": "lan", "node_id": "node-1", "tool": "run-sql-write", "arguments": ARGUMENTS,
                          "now": NOW, "max_seconds": 120, "clock_slack_seconds": 5, **change})


def _check_refused(verdict, *, signed=None, **change):
    with pytest.raises(S.SignatureRefused) as refused:
        _checked(S.opened(signed or _signed()), **change)
    assert refused.value.verdict == verdict
    return str(refused.value)


# --------------------------------------------------------------------------- #
# The call that was signed
# --------------------------------------------------------------------------- #
def test_the_signed_object_is_the_one_nears_python_client_makes():
    """Made here as py-near makes it (omni_balance/manager.py): its two libraries, its four fields."""
    import base58
    from nacl.signing import SigningKey

    private, public = S.new_key_pair()
    payload = json.dumps({"signer_id": "u-1", "verifying_contract": "n-1", "deadline": "2026-12-22T03:00:00Z",
                          "nonce": "7", "intents": [{"intent": S.INTENT, "tool": "run-cmd", "arguments": {"a": 1}}]})
    key = SigningKey(base58.b58decode(private.removeprefix("ed25519:"))[:32])
    signature = base58.b58encode(key.sign(payload.encode("utf-8")).signature).decode("utf-8")

    call = S.opened({"standard": "raw_ed25519", "payload": payload, "signature": "ed25519:" + signature,
                     "public_key": "ed25519:" + base58.b58encode(bytes(key.verify_key)).decode("utf-8")})
    assert (call.public_key, call.tool, call.arguments, call.nonce) == (public, "run-cmd", {"a": 1}, 7)


def test_a_key_with_a_blank_after_it_is_not_the_key():
    private, _public = S.new_key_pair()
    with pytest.raises(S.SigningKeyError):
        S.public_key_of(private + " ")


def test_the_call_that_was_signed_opens_and_is_this_call():
    # Through JSON and back, as it travels.
    call = S.opened(json.loads(json.dumps(_signed())))
    _checked(call)
    assert (call.signer_id, call.node_id, call.tool, call.nonce, call.arguments, call.public_key) == (
        "lan", "node-1", "run-sql-write", 1766372400000000, ARGUMENTS, PUBLIC)
    assert call.deadline == NOW + timedelta(seconds=60) and len(call.payload_sha256) == 64


def test_a_call_with_no_signature_is_said_missing():
    _refused(None, S.MISSING)


@pytest.mark.parametrize("rewrite", [
    lambda payload: json.dumps(json.loads(payload), ensure_ascii=False),
    lambda payload: json.dumps(json.loads(payload), separators=(",", ":"), ensure_ascii=False, sort_keys=True),
    lambda payload: json.dumps(json.loads(payload), separators=(",", ":")),
    lambda payload: payload + " ",
    lambda payload: payload.replace("SQL-A", "SQL-B"),
    lambda payload: payload.replace('"nonce":"1766372400000000"', '"nonce":"1766372400000001"'),
    lambda payload: payload.replace("T03:01:00Z", "T04:01:00Z"),
], ids=["spaces", "sorted keys", "escaped letters", "one space after", "another server", "a higher nonce",
        "a later deadline"])
def test_no_other_writing_of_the_payload_rides_the_signature(rewrite):
    signed = _signed()
    payload = rewrite(signed["payload"])
    assert payload != signed["payload"]
    _refused({**signed, "payload": payload}, S.INVALID)


def test_a_signature_or_a_key_of_another_pair_does_not_hold():
    signed, (other_private, other_public) = _signed(), S.new_key_pair()
    _refused({**signed, "public_key": other_public}, S.INVALID)
    _refused({**signed, "signature": _signed(other_private)["signature"]}, S.INVALID)
    _refused({**signed, "signature": _signed(nonce=5)["signature"]}, S.INVALID)
    raw = bytearray(S.b58decode(signed["signature"][len(S.KEY_PREFIX):]))
    raw[10] ^= 1
    _refused({**signed, "signature": S.KEY_PREFIX + S.b58encode(bytes(raw))}, S.INVALID)


# --------------------------------------------------------------------------- #
# A payload that could be read two ways, though truly signed
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text", [
    lambda whole: whole.replace('"nonce":', '"nonce":"1","nonce":'),
    lambda whole: whole.replace('"tool":', '"tool":"read-store","tool":'),
    lambda whole: whole.replace('"server_id":', '"server_id":"SQL-B","server_id":'),
    lambda whole: whole.replace('"server_id":', '"server_\\u0069d":"SQL-B","server_id":'),
], ids=["the nonce", "the tool", "deep in the arguments", "one of them escaped"])
def test_a_key_stated_twice_is_refused_wherever_it_is(text):
    whole = _signed()["payload"]
    assert text(whole) != whole
    _refused(_signed_text(text(whole)), S.UNREADABLE, "each key once")


@pytest.mark.parametrize("payload", [
    "not json", "", "[]", "null", '"text"', "{} {}", "\ufeff{}", "[" * 100000, '{"a":' + "9" * 5000 + "}",
], ids=["not json", "empty", "a list", "null", "a text", "two objects", "a byte order mark", "nested without end",
        "a number without end"])
def test_a_payload_that_is_no_json_object_is_refused_not_raised(payload):
    _refused(_signed_text(payload), S.UNREADABLE)


def test_a_payload_holds_exactly_its_fields():
    for name in ("signer_id", "verifying_contract", "deadline", "nonce", "intents"):
        payload = _payload()
        del payload[name]
        _refused(_signed_text(payload), S.UNREADABLE, "exactly")
    _refused(_signed_text(_payload(note="x")), S.UNREADABLE, "exactly")
    for name in ("signer_id", "verifying_contract"):
        for value in ("", None, 5, ["lan"]):
            _refused(_signed_text(_payload(**{name: value})), S.UNREADABLE, "signer_id")


def test_a_signed_call_carries_one_intent_of_exactly_its_fields():
    (intent,) = _payload()["intents"]
    for intents in ([intent, intent], [intent, {**intent, "tool": "delete-files"}], [], intent, None):
        _refused(_signed_text(_payload(intents=intents)), S.UNREADABLE, "one intent")
    for changed in ({**intent, "memo": "x"}, {k: v for k, v in intent.items() if k != "arguments"}, "mcp_call"):
        _refused(_signed_text(_payload(intents=[changed])), S.UNREADABLE, "exactly")
    for changed in ({"intent": "transfer"}, {"tool": 5}, {"arguments": []}, {"arguments": "{}"}, {"arguments": None}):
        _refused(_signed_text(_payload(intents=[{**intent, **changed}])), S.UNREADABLE, "mcp_call")


@pytest.mark.parametrize("nonce", [
    5, 5.0, True, None, "", "0", "-1", "+1", " 1", "1 ", "1.0", "1e3", "0x10", "1_000", "\u0661", "\u00b2",
    str(2**63), "9" * 19, "9" * 40])
def test_a_nonce_is_a_decimal_string_a_store_can_hold(nonce):
    _refused(_signed_text(_payload(nonce=nonce)), S.UNREADABLE, "nonce")


def test_the_largest_nonce_opens_and_a_signer_makes_none_beyond_it():
    assert S.opened(_signed(nonce=S.MAX_NONCE)).nonce == 2**63 - 1
    for nonce in (0, -1, S.MAX_NONCE + 1, True, "5", 5.0):
        with pytest.raises(ValueError):
            _signed(nonce=nonce)


@pytest.mark.parametrize("deadline", [
    None, 1766372460, "", "2026-12-22", "2026-12-22 03:01:00Z", "2026-12-22T03:01:00", "2026-12-22T03:01:00+07:00",
    "2026-12-22T03:01:00.5Z", "2026-12-22T03:01:00Z ", "2026-13-22T03:01:00Z", "2026-12-22T25:01:00Z"])
def test_a_deadline_is_written_one_way(deadline):
    _refused(_signed_text(_payload(deadline=deadline)), S.UNREADABLE, "deadline")


# --------------------------------------------------------------------------- #
# The object around the payload
# --------------------------------------------------------------------------- #
def test_the_signed_object_holds_exactly_its_fields():
    signed = _signed()
    for value in ("text", [], [signed], {}, {**signed, "hash": "x"}, {k: v for k, v in signed.items() if k != "standard"}):
        _refused(value, S.UNREADABLE, "exactly")
    for standard in ("nep413", "RAW_ED25519", None):
        _refused({**signed, "standard": standard}, S.UNREADABLE, "standard")
    for payload in (json.loads(signed["payload"]), None, signed["payload"].encode()):
        _refused({**signed, "payload": payload}, S.UNREADABLE, "text that was signed")
    _refused({**signed, "payload": "\ud800"}, S.UNREADABLE)


@pytest.mark.parametrize("field, size", [("public_key", 32), ("signature", 64)])
def test_a_key_and_a_signature_are_base58_of_their_own_size(field, size):
    signed = _signed()
    right = signed[field][len(S.KEY_PREFIX):]
    wrong = [None, 5, "", right, "secp256k1:" + right, "ED25519:" + right, S.KEY_PREFIX, S.KEY_PREFIX + "0OIl",
             S.KEY_PREFIX + right[:-1] + "\u0131", S.KEY_PREFIX + right[:5] + " " + right[5:], S.KEY_PREFIX + "1" * 5000]
    wrong += [S.KEY_PREFIX + S.b58encode(b"\x07" * length) for length in (1, size - 1, size + 1, 96 - size)]
    wrong.append(S.KEY_PREFIX + "1" + right)  # one more zero byte in front: the same number, another length
    for value in wrong:
        _refused({**signed, field: value}, S.UNREADABLE)


# --------------------------------------------------------------------------- #
# The call that arrived
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("change, says", [
    ({"user_id": "minh"}, "another user"),
    ({"user_id": "Lan"}, "another user"),
    ({"node_id": "node-2"}, "another node"),
    ({"tool": "delete-files"}, "not delete-files"),
])
def test_a_call_signed_by_or_for_another_is_refused_without_naming_who(change, says):
    text = _check_refused(S.OTHER_CALL, **change)
    assert says in text
    assert "lan" not in text.split() and "node-1" not in text


@pytest.mark.parametrize("sent", [
    {"commit": 1}, {"commit": 1.0}, {"commit": "true"}, {"commit": None}, {"timeout_seconds": 60.0},
    {"timeout_seconds": "60"}, {"note": "Tri\u0301"}, {"more": 1}, {"server_id": "sql-a"},
], ids=["1 for true", "1.0 for true", "a text for true", "null for true", "60.0 for 60", "a text for 60",
        "the same letters composed another way", "one field more", "another case"])
def test_arguments_that_differ_at_all_are_another_call(sent):
    # Python says 1 == True == 1.0, so comparing the two objects would let these through.
    _check_refused(S.OTHER_CALL, arguments={"request": {**ARGUMENTS["request"], **sent}})


def test_a_list_in_another_order_is_another_call_and_an_object_in_another_order_is_not():
    signed = _signed(arguments={"files": ["a", "b"], "force": False})
    _check_refused(S.OTHER_CALL, signed=signed, arguments={"files": ["b", "a"], "force": False})
    for other in (None, [], {}, {"files": ["a", "b"]}, {"files": ["a", "b"], "force": 0}):
        _check_refused(S.OTHER_CALL, signed=signed, arguments=other)
    _checked(S.opened(signed), arguments={"force": False, "files": ["a", "b"]})


@pytest.mark.parametrize("seconds_left, holds", [
    (60, True), (0, True), (-5, True), (-6, False), (120, True), (125, True), (126, False), (86400, False)])
def test_a_deadline_is_neither_past_nor_further_off_than_the_node_allows(seconds_left, holds):
    signed = _signed(deadline=NOW + timedelta(seconds=seconds_left))
    if holds:
        _checked(S.opened(signed))
    else:
        text = _check_refused(S.DEADLINE, signed=signed)
        assert ("passed" in text) == (seconds_left < 0)


def test_a_deadline_is_the_same_moment_whatever_zone_it_was_given_in():
    hanoi = timezone(timedelta(hours=7))
    assert S.opened(_signed(deadline=(NOW + timedelta(seconds=60)).astimezone(hanoi))).deadline == NOW + timedelta(seconds=60)
    with pytest.raises(ValueError, match="aware"):
        _signed(deadline=datetime(2026, 12, 22, 3, 1, 0))


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw", [b"", b"\x00", b"\x00\x00\x01", b"\x00" * 32, b"\xff" * 64, b"\x00" * 5 + b"\x07" * 27])
def test_base58_keeps_every_leading_zero(raw):
    assert S.b58decode(S.b58encode(raw)) == raw


def test_base58_is_the_one_near_and_bitcoin_write():
    assert S.b58encode(b"Hello World!") == "2NEpo7TZRRrLZSi2U"
    assert S.b58encode(bytes.fromhex("0000287fb4cd")) == "11233QC4"


def test_a_key_pair_is_fresh_and_its_public_half_is_the_one_kept():
    private, public = S.new_key_pair()
    assert (private, public) != S.new_key_pair()
    assert S.public_key_of(private) == S.held_public_key(f" {public}\n") == public
    assert len(S.fingerprint(public)) == 24 and S.fingerprint(public) != S.fingerprint(PUBLIC)


def test_a_private_key_whose_public_half_is_anothers_is_refused():
    mine = S.b58decode(PRIVATE[len(S.KEY_PREFIX):])
    other = S.b58decode(S.new_key_pair()[0][len(S.KEY_PREFIX):])
    with pytest.raises(S.SigningKeyError, match="does not match"):
        S.public_key_of(S.KEY_PREFIX + S.b58encode(mine[:32] + other[32:]))


def test_no_message_ever_repeats_a_private_key():
    secret = PRIVATE[len(S.KEY_PREFIX):]
    said = []
    for given in (PRIVATE, secret, f" {PRIVATE} ", PRIVATE + "0", PRIVATE + "x", PRIVATE[:-3], PRIVATE + secret):
        for ask in (S.held_public_key, S.fingerprint):
            with pytest.raises(S.SigningKeyError) as refused:
                ask(given)
            said.append(refused.value)
        for field in ("public_key", "signature"):
            with pytest.raises(S.SignatureRefused) as refused:
                S.opened({**_signed(), field: given})
            said.append(refused.value)
    for damaged in (secret, PRIVATE + "0", PRIVATE[:-3], PRIVATE + secret):
        with pytest.raises(S.SigningKeyError) as refused:
            S.sign_call(damaged, signer_id="lan", node_id="n", deadline=NOW, nonce=1, tool="t", arguments={})
        said.append(refused.value)
    for error in said:
        assert secret[:12] not in str(error) and secret[-12:] not in str(error), "the value, or a part of it"
        assert error.__cause__ is None and error.__suppress_context__ or error.__context__ is None


# --------------------------------------------------------------------------- #
# Keys nobody holds, and second writings (found by these tests while 2.7.0.31 was built)
# --------------------------------------------------------------------------- #
def test_a_public_key_that_needs_no_private_key_is_refused():
    """The identity point: with it as the key, R = identity and S = 0 verify for every message ever written - so a node
    that held it would run whatever dbabrain.dev sent under that key."""
    identity = bytes([1]) + bytes(31)
    with pytest.raises((S.SigningKeyError, S.SignatureRefused)):
        S.opened({"standard": S.STANDARD, "payload": _signed()["payload"],
                  "public_key": S.held_public_key(S.KEY_PREFIX + S.b58encode(identity)),
                  "signature": S.KEY_PREFIX + S.b58encode(identity + bytes(32))})


@pytest.mark.parametrize("deadline", ["2026-12-22T3:1:0Z", "2026-12-22t03:01:00z", "\u0662026-12-22T03:01:00Z"])
def test_a_deadline_written_loosely_is_refused(deadline):
    with pytest.raises(S.SignatureRefused):
        S.opened(_signed_text(_payload(deadline=deadline)))


#: The curve's eight points of small order by their y, and the second writings of 0 and 1; the sign bit is the other x.
_P = 2**255 - 19
_SMALL_Y = [0, 1, _P - 1, _P, _P + 1,
            int.from_bytes(bytes.fromhex("26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05"), "little"),
            int.from_bytes(bytes.fromhex("c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a"), "little")]


@pytest.mark.parametrize("sign", [0, 1])
@pytest.mark.parametrize("y", _SMALL_Y)
def test_no_point_of_small_order_is_a_public_key(y, sign):
    raw = (y | sign << 255).to_bytes(32, "little")
    with pytest.raises(S.SigningKeyError, match="anybody could sign"):
        S.held_public_key(S.KEY_PREFIX + S.b58encode(raw))


def test_every_key_made_here_is_taken():
    for _ in range(50):
        _private, public = S.new_key_pair()
        assert S.held_public_key(public) == public


def test_a_bare_seed_is_no_private_key():
    """32 bytes read as a public key too: pasted there it would be stored and shown, so nothing here is ever one."""
    private, _public = S.new_key_pair()
    seed = S.KEY_PREFIX + S.b58encode(S.b58decode(private[len(S.KEY_PREFIX):])[:32])
    with pytest.raises(S.SigningKeyError):
        S.public_key_of(seed)


def test_a_nonce_with_leading_zeros_is_refused():
    with pytest.raises(S.SignatureRefused):
        S.opened(_signed_text(_payload(nonce="007")))
