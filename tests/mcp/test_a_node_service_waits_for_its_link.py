"""A node kept running by the daemon waits for its link and for its registration; it never asks for either.

Run by the daemon as a service (the worker, 2026-11-16), nobody is looking at ``dbabrain mcp connect``'s output: a
node with no token that tried to link would end, be started again and try again, all day. So ``--wait-for-link``
never starts a link. With no token it says once what is missing and reads the store again each minute, and a
token arriving from a ``connect`` run by hand is the one it connects with. A token the Worker refuses is set aside the
same way, never retried against the Worker in a loop.

2.3 (the operator, 2026-12-17: *no registration, no relay*; no fallback): a node links only with its dbabrain key -
the 0.38 device sign-in is gone - and starts its relay only once its linked account is an admin of its users and its
registration holds whole (dbabrain.dev's signed status within N). By hand a node not ready ends saying why; as a
service it waits, saying why once. Linking needs neither: a node is linked before it registers. Since 2.3 the token
is read from the node's row of the runtime store (``db.node_certificate``), and the relay starts only at the address
its server record names - that half is held in ``test_mcp_connect_links_by_the_nodes_key.py``; here the record holds.
"""

from __future__ import annotations

import re
import types
from pathlib import Path

import pytest

from dbabrain.db import node_certificate
from dbabrain.lib import mcp_tools as M
from dbabrain.mcp import cli, relay

#: A node's MCP settings as shipped: the command reads them before it links.
SETTINGS = M.parse_mcp_tools(M.DEFAULTS)


class _Node:
    """The node's row of the store as a sequence of reads: each read answers the next state (an exception:
    unreadable)."""

    def __init__(self, reads: list) -> None:
        self.reads = list(reads)
        self.data_dir = Path(".")
        self._secrets = None
        self._redactor = None
        self.read_count = 0

    def registration(self):
        self.read_count += 1
        read = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
        if isinstance(read, Exception):
            raise read
        return node_certificate.Held(node_id="n-1", **read)


def _token(value: str) -> dict[str, str]:
    return {"node_token": value}


@pytest.fixture(autouse=True)
def _a_server_record_that_holds(monkeypatch):
    """The address half - and whose service it is (2.7.0.67) - is another test's; here every node holds a record that holds - and asking for it reads
    nothing of the sequence above."""
    monkeypatch.setattr(relay, "server_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "service_why", lambda _node, **_k: "")


def _connect(node, **kwargs):
    kwargs.setdefault("ready", lambda: "")
    relay.connect_node(node, accounts_of=list, accounts_answered=lambda _terms: None, **kwargs)


def test_a_node_with_no_token_waits_and_reads_the_store_again(capsys):
    node = _Node([{}, {}, _token("t-1")])
    sleeps: list[int] = []
    assert relay.wait_for_token(node, sleep=sleeps.append) == "t-1"
    assert sleeps == [relay.LINK_WAIT_SECONDS] * 2
    said = capsys.readouterr().err
    assert said.count("not linked") == 1, "the missing link is said once, not every minute"
    assert "dbabrain mcp connect" in said


def test_the_service_never_starts_a_link(monkeypatch):
    monkeypatch.setattr(relay, "link_by_key", lambda *_a, **_k: pytest.fail("the service linked by itself"))
    node = _Node([{}, _token("t-1")])
    connected: list[str] = []
    _connect(node, wait_for_link=True, sleep=lambda _s: None, run=connected.append)
    assert connected == ["t-1"]


def test_a_refused_token_is_set_aside_until_a_new_one_is_stored(capsys):
    # Each try reads the store twice (its token, then what it connects with), and a refused one once more - was this node linked
    # again itself? Three of the reads are the tries'.
    node = _Node([_token("old")] * 5 + [_token("new")])
    sleeps: list[int] = []
    tried: list[str] = []

    def run(token: str) -> None:
        tried.append(token)
        if token == "old":
            raise relay.TokenRefused("dbabrain.dev refused this node's token (401) - it was unlinked; run "
                                     "`dbabrain mcp connect --relink`.")

    _connect(node, wait_for_link=True, sleep=sleeps.append, run=run)
    assert tried == ["old", "new"], "the refused token was never tried against the Worker again"
    assert len(sleeps) == 2
    assert "--relink" in capsys.readouterr().err


@pytest.mark.parametrize("linked_here, told_of", [(False, 1), (True, 0)], ids=["ended by somebody else", "this node linked again"])
def test_a_token_ended_from_elsewhere_is_said_on_the_nodes_chat(monkeypatch, linked_here, told_of):
    """Whoever holds the account's dbabrain key, or gets one approval of a code, links another machine in this node's place: its
    token ends, and the node said so in its own log alone (the review of 2026-12-25)."""
    from dbabrain.mcp import told

    said: list[str] = []
    monkeypatch.setattr(told, "_queued", lambda _node, text, kind: said.append(f"{kind}: {text}") or "")
    monkeypatch.setattr(relay, "linked_again", lambda _node, _token: linked_here)
    node = _Node([_token("old")] * 4 + [_token("new")])

    def run(token: str) -> None:
        if token == "old":
            raise relay.TokenRefused("dbabrain.dev refused this node's token (401)")

    _connect(node, wait_for_link=True, sleep=lambda _s: None, run=run)

    assert len(said) == told_of
    assert all(text.startswith("failed: ERROR|") and "key-request" in text and "--relink" in text for text in said)


def _held(token: str, certificate: str) -> dict[str, str]:
    return {"node_token": token, "certificate": certificate}


def test_a_refused_registration_waits_reading_only_the_store_until_a_new_certificate_is_there(capsys):
    """2026-12-18: dbabrain.dev answered 409 - the certificate revoked - and the service tried again every minute for
    ever, each try a request row on dbabrain.dev. Now it says so once and reads only its store until `dbabrain mcp
    register` has written another certificate there; then it connects with it."""
    node = _Node([_held("t", "c-revoked")] * 5 + [_held("t", "c-new")])
    sleeps: list[int] = []
    asked: list[str] = []
    tried: list[str] = []

    def ready() -> str:
        asked.append("ready")
        return ""

    def run(token: str) -> None:
        tried.append(token)
        if len(tried) == 1:
            raise relay.RegistrationRefused("dbabrain.dev refused this node's connection (409): node n-1's certificate "
                                            "c-1 was revoked. Its admin registers it again - `dbabrain mcp register`")

    _connect(node, wait_for_link=True, ready=ready, sleep=sleeps.append, run=run)

    assert tried == ["t", "t"], "connected again once the new certificate was there"
    assert sleeps == [relay.LINK_WAIT_SECONDS] * 3, "the store read each minute, never a loop"
    assert asked == ["ready", "ready"], "dbabrain.dev was not asked while the node waited"
    said = capsys.readouterr().err
    assert said.count("was revoked") == 1 and said.count("waiting for a new registration certificate") == 1


def test_a_new_token_ends_the_wait_too(capsys):
    """A relink writes another token; the registration made after it, another certificate - either is a change."""
    node = _Node([_held("t-old", "c")] * 3 + [_held("t-new", "c")])
    tried: list[str] = []

    def run(token: str) -> None:
        tried.append(token)
        if len(tried) == 1:
            raise relay.RegistrationRefused("dbabrain.dev refused this node's connection (403): this node_id is "
                                            "registered for another node token")

    _connect(node, wait_for_link=True, sleep=lambda _s: None, run=run)
    assert tried == ["t-old", "t-new"]


def test_by_hand_a_refused_registration_ends_in_its_sentence():
    def run(_token: str) -> None:
        raise relay.RegistrationRefused("dbabrain.dev refused this node's connection (409): ended")

    with pytest.raises(relay.RegistrationRefused, match="409"):
        _connect(_Node([_held("t", "c")]), run=run)


def test_a_relay_that_stops_for_another_reason_waits_before_it_starts_again(capsys):
    node = _Node([_token("t")])
    sleeps: list[int] = []
    tried: list[str] = []

    def run(token: str) -> None:
        tried.append(token)
        if len(tried) == 1:
            raise relay.RelayError("dbabrain.dev's key terms could not be kept - the relay stops")

    _connect(node, wait_for_link=True, sleep=sleeps.append, run=run)
    assert tried == ["t", "t"] and sleeps == [relay.LINK_WAIT_SECONDS], "never a loop against dbabrain.dev"
    assert "could not be kept" in capsys.readouterr().err


def test_a_store_it_cannot_read_is_named_as_the_reason(capsys):
    node = _Node([RuntimeError("no key"), _token("t")])
    relay.wait_for_token(node, sleep=lambda _s: None)
    assert "DBABRAIN_SECRET_KEY" in capsys.readouterr().err


def test_by_hand_a_store_it_cannot_read_ends_in_a_sentence():
    with pytest.raises(relay.RelayError, match="DBABRAIN_SECRET_KEY"):
        _connect(_Node([RuntimeError("no key")]), run=lambda _t: pytest.fail("connected"))


def test_a_link_that_was_not_made_ends_in_a_sentence(monkeypatch, capfd):
    # capfd, not capsys: `connect` hands faulthandler sys.stderr (SIGUSR1 dumps the stacks, on Linux), which needs a
    # real file under it - capsys's has no fileno, and 2.6.0's CI failed here on Linux while Windows, with no
    # SIGUSR1, never reached it.
    def refused(*_a, **_k):
        raise relay.RelayError("dbabrain.dev did not link this node with its key (403: key_revoked)")

    monkeypatch.setattr(relay, "connect_node", refused)
    users = types.SimpleNamespace(accounts_of=list, redeem_invite=None, pending_invites=list,
                                  accounts_answered=lambda _terms: None)
    monkeypatch.setattr(cli, "_node", lambda _home: types.SimpleNamespace(users=lambda: users, settings=SETTINGS))
    assert cli.main(["connect"]) == 1
    err = capfd.readouterr().err
    assert "key_revoked" in err and "Traceback" not in err


def test_relink_and_wait_for_link_are_not_asked_together(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_node", lambda _home: types.SimpleNamespace(settings=SETTINGS))
    assert cli.main(["connect", "--relink", "--wait-for-link"]) == 2
    assert "one of them" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# No registration, no relay (plan A7, 2.3)
# --------------------------------------------------------------------------- #
def test_by_hand_the_relay_does_not_start_before_the_node_is_ready():
    with pytest.raises(relay.RelayError, match="does not start - the linked account is no admin"):
        _connect(_Node([_token("t")]), ready=lambda: "the linked account is no admin of this node's users.",
                 run=lambda _t: pytest.fail("connected"))


def test_as_a_service_it_waits_until_the_node_is_ready_and_says_why_once(capsys):
    whys = iter(["this node's registration does not hold - no signed answer kept."] * 3 + [""])
    slept: list[int] = []
    connected: list[str] = []

    _connect(_Node([_token("t")]), wait_for_link=True, ready=lambda: next(whys), sleep=slept.append,
             run=connected.append)

    assert connected == ["t"] and len(slept) == 3
    assert capsys.readouterr().err.count("does not start") == 1


def test_a_node_not_linked_yet_links_first_then_asks_whether_it_is_ready(monkeypatch):
    linked: list[str] = []
    monkeypatch.setattr(relay, "link_by_key", lambda *_a, **_k: {"node_token": "t-new", "email": "o@example.org",
                                                                  "server_record": "dbbu1.r.s",
                                                                  "server": "https://w.example"})
    monkeypatch.setattr(relay, "store_token", lambda _node, token, account, record: linked.append(token))
    monkeypatch.setattr(relay, "machine_name", lambda: "pc")

    with pytest.raises(relay.RelayError, match="does not start - not registered"):
        _connect(_Node([{}]), ready=lambda: "not registered.", run=lambda _t: pytest.fail("connected"))
    assert linked == ["t-new"], "linked before it registers - the registration needs the link"


@pytest.mark.parametrize("ended, said", [
    ({"node": "OLD-PC", "linked_at": 1797800000, "node_id": "n-1"}, r"ENDED the account's link of OLD-PC, linked 2026-12-20 .* UTC, node n-1: .*--relink` there"),
    ({"node": "OLD\x1b[2J\nPC", "linked_at": 0, "node_id": None}, r"link of OLD\[2JPC: Claude reaches that machine no more"),
    ({"node": "", "linked_at": 0, "node_id": None}, "link of a machine that gave no name"),
    ({"node": "pc", "linked_at": 0, "node_id": "n-1"}, "replaced the earlier link of pc, node n-1 - this machine's own"),
    (None, "No other machine was linked"),
    ("", "A machine this account linked before is unlinked"),
])
def test_a_new_link_says_whose_it_ended(ended, said):
    """2.10.0.29: an account has one link, and the machine cut off was named nowhere. A site from before 2.11 does not say (the last case)."""
    assert re.search(said, relay.link_that_ended(ended, here="pc"))


class _Users:
    def __init__(self, admin_why: str = "") -> None:
        self.admin_why = admin_why

    def check_linked_admin(self, _account):
        from dbabrain.lib.mcp_users import McpUsersError

        if self.admin_why:
            raise McpUsersError(self.admin_why)


@pytest.fixture
def statuses(monkeypatch):
    asked: list[int] = []
    monkeypatch.setattr(relay, "keep_status", lambda _node: asked.append(1))
    return asked


@pytest.mark.parametrize("linked, users, registration, says", [
    ("", _Users(), "", "does not know the account it was linked for"),
    ("owner@example.org", _Users("the linked account is no admin of this node's users"), "", "dbabrain mcp register"),
    ("owner@example.org", _Users(), "the registration certificate was revoked", "was revoked"),
    ("owner@example.org", _Users(), "", ""),
], ids=["not linked", "not its users' admin", "a registration that does not hold", "ready"])
def test_ready_asks_the_link_the_admin_and_the_whole_registration(monkeypatch, statuses, linked, users,
                                                                   registration, says):
    monkeypatch.setattr(relay, "stored_account", lambda _node: linked)
    monkeypatch.setattr(relay, "registration_why", lambda _node: registration)

    why = cli._ready(object(), users)

    assert (says in why) if says else why == ""


def test_ready_asks_dbabrain_dev_first_and_a_failed_try_is_said_not_taken_for_an_answer(monkeypatch, capsys):
    monkeypatch.setattr(relay, "stored_account", lambda _node: "owner@example.org")
    monkeypatch.setattr(relay, "keep_status", lambda _node: (_ for _ in ()).throw(relay.RelayError("503")))
    monkeypatch.setattr(relay, "registration_why", lambda _node: "the registration certificate has no signed answer")

    why = cli._ready(object(), _Users())

    assert "no signed answer" in why and "not refreshed (503)" in capsys.readouterr().err
