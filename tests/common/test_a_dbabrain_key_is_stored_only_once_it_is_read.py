"""A dbabrain key from dbabrain.dev is kept only once it is read, and its standing is said (1.0.0, K3).

`key-request` is a device sign-in, and the key it ends with has already replaced the account's
earlier key on dbabrain.dev when it arrives. So the order is held here, against a fake dbabrain.dev:
the store must open BEFORE anything is asked (a key handed over and then not storable is lost), the
key must READ before it is kept (one signed by a key this release does not know would fail every
gate later), and it is read back from the store before the command says it is done.

The key goes to secrets/secret_text.json only where that file is the store's source (a master), never into
init's empty one (ORD 535 P05) - and a code
dbabrain.dev ends is said as expired, with what to run (P04).

`key-status` says the standing offline and keeps dbabrain.dev's answer for the gate - a revoked key
ends at once, and a check that could not reach dbabrain.dev changes nothing. Since 2.3 the key decides
only the link (``mcp_link``): the premium features are the node's registration certificate's, kept in
the node's runtime store - which common.cli never reaches, so `key-status` says nothing about it.

2.3 (the operator, 2026-12-17, plan 0b.15): dbabrain.dev's address is never a constant of the code.
`key-request` states it (``server``, an https origin - required), and the key it gets must name that
very address, signed (``srv``), or nothing is stored; `key-status` asks at the key's own ``srv``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.common import dbabrain_key_admin as admin
from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib import errors
from dbabrain.lib import secret_text

from tests.lib.test_dbabrain_key import SERVER, Signer

PASSPHRASE = "a-throwaway-passphrase-for-this-test-only"
NOW = datetime(2026, 11, 21, tzinfo=timezone.utc)


class FakeDev:
    """dbabrain.dev's device sign-in and key status, answering by the path asked."""

    def __init__(self, signer: Signer, *, approve_after: int = 1, key: str | None = None) -> None:
        self.signer = signer
        self.key = key if key is not None else signer.token(issued=NOW)
        self.polls_left = approve_after
        self.asked: list[tuple[str, str, dict | None, str]] = []
        self.status_answer: tuple[int, dict] = (200, {"kid": "k-1", "state": "active"})

    def __call__(self, method, url, *, body=None, bearer="", timeout=30):
        self.asked.append((method, url, body, bearer))
        assert url.startswith(f"{SERVER}/"), f"asked at {url} - not the address stated"
        if url.endswith("/node/link/start"):
            return 200, {"device_code": "dev-1", "user_code": "ABCD-EFGH", "interval": 2, "expires_in": 600,
                         "verification_uri": "https://dev.example/link?code=ABCD-EFGH"}
        if url.endswith("/node/link/poll"):
            self.polls_left -= 1
            if self.polls_left > 0:
                return 428, {"error": "authorization_pending"}
            return 200, {"email": "a@example.com", "dbabrain_key": self.key}
        if url.endswith("/key/status"):
            if isinstance(self.status_answer, Exception):
                raise self.status_answer
            return self.status_answer
        raise AssertionError(url)


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    data = tmp_path / "data"
    data.mkdir()
    return data


def _request(data, fake, **kwargs):
    kwargs.setdefault("server", SERVER)
    return admin.request_key(data, http=fake, sleep=lambda _s: None, say=lambda _t: None,
                             public_keys=fake.signer.keys, now=NOW, **kwargs)


def test_an_approved_key_is_stored_and_read_back(node):
    fake = FakeDev(Signer(), approve_after=3)

    answer = _request(node, fake, node="lab-node")

    assert secret_text.load_secret_text(node, key=PASSPHRASE)[dk.KEY_REF] == fake.key
    assert answer["state"] == "active" and answer["replaced"] is False
    assert answer["key"]["email"] == "a@example.com"
    assert fake.asked[0][2] == {"purpose": "key", "node": "lab-node"}


def test_the_key_itself_is_never_in_the_answer(node):
    fake = FakeDev(Signer())

    answer = _request(node, fake)

    assert fake.key not in json.dumps(answer)
    assert fake.key.split(".")[2] not in json.dumps(answer)


def test_a_store_that_does_not_open_stops_it_before_dbabrain_dev_is_asked(node, monkeypatch):
    secret_text.set_secret_text(node, "OTHER", "x", key="the-real-passphrase")
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, "a-wrong-passphrase")
    fake = FakeDev(Signer())

    with pytest.raises(errors.InvalidConfig):
        _request(node, fake)

    assert fake.asked == [], "a key asked for and not storable would be lost - and replace the earlier one"


def test_no_passphrase_is_said_before_anything_is_asked(node, monkeypatch):
    monkeypatch.delenv(secret_text.SECRET_KEY_ENV_VAR)
    fake = FakeDev(Signer())

    with pytest.raises(errors.NotConfigured, match="passphrase"):
        _request(node, fake)

    assert fake.asked == []


def test_a_key_this_release_cannot_read_is_refused_and_not_stored(node):
    stranger = Signer()
    fake = FakeDev(Signer(), key=stranger.token(issued=NOW))

    with pytest.raises(errors.Refused, match="upgrade dbabrain"):
        _request(node, fake)

    assert dk.KEY_REF not in secret_text.load_secret_text(node, key=PASSPHRASE)


def test_a_second_key_replaces_the_first(node):
    signer = Signer()
    _request(node, FakeDev(signer, key=signer.token(issued=NOW, kid="k-old")))

    answer = _request(node, FakeDev(signer, key=signer.token(issued=NOW, kid="k-new")))

    assert answer["replaced"] is True and answer["key"]["kid"] == "k-new"


def test_a_master_keeps_the_key_in_its_plaintext_source_too(node, tmp_path):
    source = tmp_path / "secrets" / "secret_text.json"
    source.parent.mkdir()
    source.write_text(json.dumps({dk.KEY_REF: "the-replaced-key"}), encoding="utf-8")
    fake = FakeDev(Signer())

    _request(node, fake, plaintext_store=source)

    assert json.loads(source.read_text(encoding="utf-8"))[dk.KEY_REF] == fake.key


def test_a_master_whose_source_lacks_the_key_gets_it_there(node, tmp_path):
    """The operator, 2026-12-15: the master still uses secrets/secret_text.json - its deploy re-encrypts from it."""
    source = tmp_path / "secrets" / "secret_text.json"
    source.parent.mkdir()
    source.write_text(json.dumps({"_notes": ["x"], "MSSQL_SOME_LOGIN": "p"}), encoding="utf-8")
    fake = FakeDev(Signer())

    _request(node, fake, plaintext_store=source)

    held = json.loads(source.read_text(encoding="utf-8"))
    assert held[dk.KEY_REF] == fake.key and held["MSSQL_SOME_LOGIN"] == "p"


def test_a_new_install_never_gets_the_key_in_a_file_in_clear(node, tmp_path):
    """ORD 535 P05: `init` writes secrets/secret_text.json on every install, and the key went into it."""
    source = tmp_path / "secrets" / "secret_text.json"
    source.parent.mkdir()
    source.write_text(json.dumps({"_notes": ["init's"]}), encoding="utf-8")
    fake = FakeDev(Signer())

    _request(node, fake, plaintext_store=source)

    assert fake.key not in source.read_text(encoding="utf-8")
    assert secret_text.load_secret_text(node, key=PASSPHRASE)[dk.KEY_REF] == fake.key


def test_a_sign_in_that_expires_is_said(node, monkeypatch):
    fake = FakeDev(Signer(), approve_after=10**9)
    clock = iter(range(0, 10**6, 300))
    monkeypatch.setattr(admin.time, "monotonic", lambda: next(clock))

    with pytest.raises(errors.Refused, match="expired"):
        _request(node, fake)


def test_a_code_dbabrain_dev_ends_is_said_as_expired_with_what_to_run(node):
    """ORD 535 P04: dbabrain.dev answered 400 expired_token before the local deadline - said as "not approved"."""
    fake = FakeDev(Signer(), approve_after=10**9)
    polls = iter([(428, {"error": "authorization_pending"}), (400, {"error": "expired_token"})])
    start = fake.__call__

    def answer(method, url, **kwargs):
        return next(polls) if url.endswith("/node/link/poll") else start(method, url, **kwargs)

    with pytest.raises(errors.Refused, match="expired before it was approved - run key-request again"):
        admin.request_key(node, server=SERVER, http=answer, sleep=lambda _s: None, say=lambda _t: None,
                          public_keys=fake.signer.keys, now=NOW)
    assert dk.KEY_REF not in secret_text.load_secret_text(node, key=PASSPHRASE)


def _status(node, fake, *, online=True, now=NOW):
    return admin.key_status(node, http=fake, online=online, public_keys=fake.signer.keys, now=now)


def test_no_key_is_a_state_with_how_to_get_one_and_nothing_is_asked(node):
    fake = FakeDev(Signer())

    answer = _status(node, fake)

    assert answer["standing"]["state"] == "none"
    assert "key-request" in answer["how_to_get"]
    assert answer["features"] == {dk.LINK_FEATURE: False}
    assert fake.asked == []


def test_key_status_with_no_key_says_what_still_runs(tmp_path, monkeypatch, capsys):
    # 1.5.0 (1.456): every feature false read as "nothing works yet" on a new install; the monitoring
    # runs without a key, and a reader who skips it is told so in the same line.
    import json as _json

    from dbabrain.common import cli_dbabrain_key
    from dbabrain.common.cli_request import _read_json_request

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("DBABRAIN_HOME", str(tmp_path))
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "test-passphrase")

    cli_dbabrain_key.run("key-status", ['{"online": false}'], read_request=_read_json_request)

    message = _json.loads(capsys.readouterr().out)["message"]
    assert message.startswith("dbabrain key: none")
    assert "metrics, SLA checks, SQL tasks and the web console" in message and "alerts" not in message
    # 2.7.0.30: the MCP tools are not said to run without a key - a local call runs as local_user_id (null as
    # shipped refuses it), a relayed one as its user; the key has nothing to do with either.
    assert "MCP tools that only read" not in message


def test_key_status_says_where_the_premium_features_are_decided_never_that_a_certificate_is_missing(tmp_path,
                                                                                                    monkeypatch, capsys):
    # 2.3 (the operator's check, 2026-12-17): a registered node read "need the node's registration certificate" as a
    # fault. common.cli reads no store, so it cannot know the certificate's state: it names where it is read.
    import json as _json

    from dbabrain.common import cli_dbabrain_key
    from dbabrain.common.cli_request import _read_json_request

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("DBABRAIN_HOME", str(tmp_path))
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "test-passphrase")

    cli_dbabrain_key.run("key-status", ['{"online": false}'], read_request=_read_json_request)

    message = _json.loads(capsys.readouterr().out)["message"]
    assert "need the node's registration certificate" not in message
    assert "the key only links this node to dbabrain.dev" in message and "dbabrain db ops-status" in message


def test_a_held_key_is_checked_online_and_the_answer_is_this_calls_alone(node):
    fake = FakeDev(Signer())
    _request(node, fake)

    answer = _status(node, fake)

    assert answer["standing"]["state"] == "active"
    assert answer["features"] == {dk.LINK_FEATURE: True}, "the key decides the link and nothing else (2.3)"
    assert fake.asked[-1][3] == fake.key, "the key is the bearer of its own check"
    assert answer["online"]["answer"]["state"] == "active" and answer["online"]["answer"]["kid"] == "k-1"
    # 2.3: nothing kept - until then runtime/dbabrain_key_status.json held it for the gate.
    assert not (node.resolve().parent / "runtime" / "dbabrain_key_status.json").exists()


def test_a_revocation_heard_online_ends_the_key_in_that_answer_and_is_not_kept(node):
    fake = FakeDev(Signer())
    _request(node, fake)
    fake.status_answer = (200, {"kid": "k-1", "state": "revoked"})

    heard = _status(node, fake)
    offline = _status(node, fake, online=False)

    assert heard["standing"]["state"] == "revoked" and heard["features"][dk.LINK_FEATURE] is False
    # The link itself asks dbabrain.dev (POST /node/link/key), which refuses a revoked key: nothing is kept here.
    assert offline["standing"]["state"] == "active" and offline["online"] == {"asked": False, "answer": None}


def test_a_check_that_cannot_reach_dbabrain_dev_is_said_and_no_earlier_answer_stands_in(node):
    fake = FakeDev(Signer())
    _request(node, fake)
    fake.status_answer = (200, {"kid": "k-1", "state": "revoked"})
    _status(node, fake)
    fake.status_answer = OSError("no route to host")

    answer = _status(node, fake)

    assert answer["standing"]["state"] == "active", "the offline check, not the earlier call's answer"
    assert answer["online"]["answer"] is None
    assert "only the offline check is said" in answer["online"]["error"]


def test_the_keys_end_is_said_by_key_status_with_no_grace(node):
    fake = FakeDev(Signer())
    _request(node, fake)

    answer = _status(node, fake, online=False, now=NOW + timedelta(days=15))

    assert answer["standing"]["state"] == "ended"
    assert answer["features"][dk.LINK_FEATURE] is False


# --------------------------------------------------------------------------- 2.3: dbabrain.dev's address
def test_key_status_asks_at_the_address_the_key_names_and_says_nothing_of_the_certificate(node):
    fake = FakeDev(Signer())
    _request(node, fake)

    answer = _status(node, fake)

    assert fake.asked[-1][1] == f"{SERVER}/key/status"
    assert "certificate" not in answer["online"], "the certificate is the store's - common.cli never reaches it"


def test_a_key_naming_no_address_is_not_asked_about_and_says_why(node):
    signer = Signer()
    token = signer.token(issued=NOW)
    payload = json.loads(dk._unb64(token.split(".")[1]))
    del payload["srv"]
    head = f"{dk.PREFIX}.{_b64(json.dumps(payload).encode())}"
    secret_text.set_secret_text(node, dk.KEY_REF, f"{head}.{_b64(signer.private.sign(head.encode()))}",
                                key=PASSPHRASE)
    fake = FakeDev(signer)

    answer = _status(node, fake)

    assert fake.asked == [] and answer["online"]["asked"] is False
    assert "dbabrain key-request" in answer["online"]["error"] and answer["features"][dk.LINK_FEATURE] is False


@pytest.mark.parametrize("server", ["", "http://dbabrain-dev.example", "https://dbabrain-dev.example/path",
                                    "dbabrain-dev.example"])
def test_key_request_without_an_https_origin_asks_nothing(node, server):
    fake = FakeDev(Signer())

    with pytest.raises(errors.RequestError, match="server"):
        _request(node, fake, server=server)

    assert fake.asked == []


def test_a_key_naming_another_address_than_the_one_asked_is_refused_and_not_stored(node):
    signer = Signer()
    token = signer.token(issued=NOW)
    payload = {**json.loads(dk._unb64(token.split(".")[1])), "srv": "https://elsewhere.example"}
    head = f"{dk.PREFIX}.{_b64(json.dumps(payload).encode())}"
    fake = FakeDev(signer, key=f"{head}.{_b64(signer.private.sign(head.encode()))}")

    with pytest.raises(errors.Refused, match="https://elsewhere.example"):
        _request(node, fake)

    assert dk.KEY_REF not in secret_text.load_secret_text(node, key=PASSPHRASE)


def test_key_request_with_no_server_refuses_before_anything_is_asked(node, monkeypatch, capsys):
    from dbabrain.common import cli_dbabrain_key

    asked = []
    monkeypatch.setattr(admin, "request_key", lambda *a, **k: asked.append(1))

    from dbabrain.common.cli_request import _read_json_request

    code = cli_dbabrain_key.run("key-request", ['{"wait": true}'], read_request=_read_json_request)

    said = json.loads(capsys.readouterr().out)
    assert code != 0 and asked == [] and "there is no default" in said["error"]


def _b64(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def test_a_null_stdin_is_not_a_console_even_where_isatty_says_it_is(monkeypatch):
    """ORD 535 P03: Windows answers `isatty()` true for a stdin on the null device, so the refusal never showed."""
    import os
    import sys

    from dbabrain.common import confirm

    with open(os.devnull, encoding="utf-8") as null:
        monkeypatch.setattr(sys, "stdin", null)
        assert confirm.stdin_is_a_console() is False


def test_key_request_with_no_console_refuses_before_dbabrain_dev_is_asked(node, monkeypatch, capsys):
    import os
    import sys

    from dbabrain.common import cli_dbabrain_key
    from dbabrain.common.cli_request import _read_json_request

    asked = []
    monkeypatch.setattr(admin, "request_key", lambda *a, **k: asked.append(1))
    with open(os.devnull, encoding="utf-8") as null:
        monkeypatch.setattr(sys, "stdin", null)
        code = cli_dbabrain_key.run("key-request", [json.dumps({"server": SERVER})],
                                    read_request=_read_json_request)

    said = json.loads(capsys.readouterr().out)
    assert code != 0 and asked == []
    assert "run it on a terminal" in said["error"] and "10 minutes" in said["error"]


def test_a_request_stopped_while_it_waits_stores_nothing_and_can_be_made_again(node):
    fake = FakeDev(Signer(), approve_after=3)

    def stopped(_seconds):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        admin.request_key(node, http=fake, sleep=stopped, say=lambda _t: None, public_keys=fake.signer.keys, now=NOW, server=SERVER)
    assert secret_text.load_secret_text(node, key=PASSPHRASE).get(dk.KEY_REF) is None

    assert _request(node, fake)["state"] == "active"


@pytest.mark.parametrize("name", ["n" * 65, "lab-node\nand a second line", "lab\u200bnode"])
def test_a_machines_name_that_is_a_text_is_refused_before_anything_is_asked(node, name):
    """It is sent out of the network and shown to the person who approves (2.9, ORD 572, DBB-06)."""
    fake = FakeDev(Signer())

    with pytest.raises(errors.RequestError, match="at most 64 characters"):
        _request(node, fake, node=name)

    assert fake.asked == []
