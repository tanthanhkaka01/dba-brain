"""A tunnel key issued before the tie it would open never opens it (2.6.0.3).

The review of the MCP log on 2026-12-19: the live key of a tie made at 03:13:13Z had been issued at 03:05:50Z and was
first seen at 06:52:32Z - it took the tie its user held at that sight. The same person, so no harm; but untying ends only
the keys the node has seen, so a key it had not seen yet came alive again when the same email was tied again, to this
user or to another. Now a key whose issue is before its tie's, by more than the node's ``pass_clock_slack_seconds``
(the two moments come from two clocks: dbabrain.dev's and the node's), is recorded ended ``before_tie`` at its first
sight. A key already live is never ended by the rule, so the upgrade ends none. On PostgreSQL the list of reasons is a
named CHECK the operator widens with ``widen-catalog-check``, read first by ``deploy-code`` as a store step.
"""

from __future__ import annotations

from datetime import timedelta

from test_a_stored_rule_is_changed_by_the_operators_command_never_by_the_start import _Catalog, _run
from test_mcp_user_keys import DAYS_14, ISSUED, SLACK, TIED, _key, _seen, store  # noqa: F401 - the fixture

from dbabrain.db import backup_catalog
from dbabrain.db import mcp_requests as M
from dbabrain.db.store_schema import KEY_END_REASONS, StoreTableNotAsBuilt
from dbabrain.lib import integrity as I

OLD_CHECK = "CHECK (ended_why IN ('expired', 'rotated', 'revoked', 'too_long'))"


def test_a_key_issued_after_its_tie_runs(store):
    assert _seen(store, "k1", issued=TIED + timedelta(minutes=1), at=TIED + timedelta(minutes=2)) == M.KEY_OK


def test_a_key_issued_within_the_clock_slack_before_its_tie_runs(store):
    # The worker's clock is set back about a minute a day: dbabrain.dev may say a moment the node has not reached.
    issued = TIED - timedelta(seconds=SLACK - 1)
    assert _seen(store, "k1", issued=issued, at=TIED + timedelta(minutes=1)) == M.KEY_OK


def test_a_key_issued_before_its_tie_is_refused_and_recorded_ended_at_its_first_sight(store):
    issued = TIED - timedelta(minutes=7, seconds=30)

    assert _seen(store, "k1", issued=issued, at=TIED + timedelta(hours=3)) == M.KEY_BEFORE_TIE
    row = _key(store, "k1")
    assert (row["ended_why"], row["ended_at"] is not None) == ("before_tie", True)
    assert _seen(store, "k1", issued=issued, at=TIED + timedelta(hours=4)) == M.KEY_BEFORE_TIE, "said again, the same"


def test_a_key_of_an_email_tied_again_to_another_user_does_not_come_alive(store):
    # lan's key was issued while lan held the email; the node never saw it. The email is tied to minh afterwards.
    issued = TIED + timedelta(hours=1)
    later = TIED + timedelta(days=1)
    M.account_untie(store, "lan", by="admin", now=later)
    M.account_untie(store, "minh", by="admin", now=later)
    M.tie_account(store, "minh", "lan@example.com", by="admin", now=later + timedelta(minutes=1))

    answer = M.key_seen(store, user_id="minh", account="lan@example.com", key_id="k-old", oauth_client_id="claude.ai",
                        issued_at=issued, expires_at=issued + timedelta(days=1), lifetime_seconds=DAYS_14,
                        clock_slack_seconds=SLACK, now=later + timedelta(minutes=2))

    assert answer == M.KEY_BEFORE_TIE and _key(store, "k-old")["ended_why"] == "before_tie"


def test_a_key_already_live_is_not_ended_by_the_rule(store):
    # Written live by a node before 2.6.0.3, as the key of 2026-12-19 was: its issue before its tie.
    issued = TIED - timedelta(minutes=10)
    with store.connect() as conn:
        binding = conn.execute("SELECT binding_id FROM mcp_user_accounts WHERE user_id = 'lan' "
                               "AND unbound_at IS NULL").fetchone()["binding_id"]
        conn.execute("INSERT INTO mcp_user_keys (key_id, binding_id, oauth_client_id, issued_at, lifetime_seconds, "
                     "expires_at, first_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     ("k-live", binding, "claude.ai", issued.strftime("%Y-%m-%dT%H:%M:%SZ"), DAYS_14,
                      (issued + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      TIED.strftime("%Y-%m-%dT%H:%M:%SZ")))

    assert _seen(store, "k-live", issued=issued, ends=issued + timedelta(days=1), at=TIED + timedelta(hours=1)) \
        == M.KEY_OK
    assert _key(store, "k-live")["ended_at"] is None


def test_a_wrong_clock_slack_is_refused_before_anything_is_read(store):
    for slack in (-1, True, 1.5):
        try:
            M.key_seen(store, user_id="lan", account="lan@example.com", key_id="k", oauth_client_id="claude.ai",
                       issued_at=ISSUED, expires_at=ISSUED + timedelta(days=1), lifetime_seconds=DAYS_14,
                       clock_slack_seconds=slack, now=ISSUED)
        except ValueError as exc:
            assert "clock_slack_seconds" in str(exc)
        else:
            raise AssertionError(f"clock_slack_seconds={slack!r} was taken")


# --------------------------------------------------------------------------- the PostgreSQL store's rule
def test_a_postgresql_store_holding_the_old_column_check_stops_its_start_naming_the_command():
    conn = _Catalog({("mcp_user_keys", "mcp_user_keys_ended_why_check"): OLD_CHECK})

    try:
        backup_catalog.hold_store_checks(conn)
    except StoreTableNotAsBuilt as exc:
        assert "widen-catalog-check --name mcp_user_keys_ended_why_check" in str(exc)
    else:
        raise AssertionError("the start went on over the old CHECK")
    assert conn.committed == {("mcp_user_keys", "mcp_user_keys_ended_why_check"): OLD_CHECK}, "nothing dropped"


def test_the_store_step_replaces_the_old_check_with_the_named_one_in_one_command(monkeypatch, capsys):
    conn = _Catalog({("mcp_user_keys", "mcp_user_keys_ended_why_check"): OLD_CHECK})

    code, answer = _run(monkeypatch, capsys, conn, "store-steps")
    assert code == 3 and [step["command"] for step in answer["data"]["steps"]] == [
        "db widen-catalog-check --name mcp_user_keys_ended_why_check --apply"]

    code, answer = _run(monkeypatch, capsys, conn, "widen-catalog-check", "--name", "mcp_user_keys_ended_why_check",
                        "--apply")
    assert code == 0 and answer["success"] is True
    assert conn.committed == {("mcp_user_keys", "ck_mcp_user_keys_ended_why"):
                              f"CHECK ({I.check_list('ended_why', KEY_END_REASONS)})"}
    assert "before_tie" in KEY_END_REASONS
    backup_catalog.hold_store_checks(conn)  # the next start goes on
