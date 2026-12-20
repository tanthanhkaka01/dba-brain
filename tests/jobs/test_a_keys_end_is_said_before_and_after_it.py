"""The certificate's end is said before it and every day after it - once a day, never every scan (1.0.0, K5; 2.3).

1.0.0 wrote this for the dbabrain key. Since 2.3 the node's registration certificate runs the premium features (the
operator, 2026-12-17), so it is what the scheduler watches: backups stopping because it ran out is the most
dangerous thing a DBA tool can do, so the warning is the feature. Inside ``certificate_warn_days`` of
``mcp_tools.json`` before ``valid_until`` the admin is warned on Telegram once a day (CRITICAL on the last day), and
not before; every day once it no longer holds, CRITICAL. Said once a day - a scheduler scans every few seconds, and a
warning repeated each scan is one nobody reads. What was said is kept beside data/, so a restart does not say a day's
warning again.

The certificate holds only while dbabrain.dev confirmed it within N seconds (the operator, 2026-12-17) - N
dbabrain.dev's, signed into the certificate (plan 0b item 16): the watch asks dbabrain.dev every N/4 seconds - only
when the certificate carries N - and a check that fails changes nothing but the time it was tried. The kept signed answer is never "the last answer stands": it ages out at N and the features stop, said.
"""

from __future__ import annotations

import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dbabrain.jobs import key_watch
from dbabrain.jobs.key_gate import KeyGate
from dbabrain.lib import mcp_users
from dbabrain.lib import secret_text

from tests.lib.test_a_node_certificate_opens_the_premium_features import (
    CONTACT_SECONDS,
    NO_CONTACT,
    keep_status,
    registered_node,
)

pytestmark = pytest.mark.real_key_gate

PASSPHRASE = "a-throwaway-passphrase-for-this-test-only"
NOW = datetime(2026, 12, 17, 8, tzinfo=timezone.utc)
WARN_DAYS = 3


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    data = tmp_path / "data"
    data.mkdir()
    signer = registered_node(data, monkeypatch, passphrase=PASSPHRASE, issued=NOW)
    return types.SimpleNamespace(data=data, signer=signer)


def _scan(node, when, said, *, check=None, warn_days=WARN_DAYS, contact=CONTACT_SECONDS):
    """One scan at ``when``. ``check`` is the try at dbabrain.dev; by default it answers ``active``, signed then."""
    data = node.data

    def fresh():
        keep_status(data, node.signer, passphrase=PASSPHRASE, checked=when)

    gate = KeyGate.for_scan(data, now=when)
    return key_watch.watch(data, gate, now=when, push=lambda level, text: said.append((level, text)),
                           check_online=check or fresh, regate=lambda: KeyGate.for_scan(data, now=when),
                           warn_days=warn_days, contact_seconds=contact)


def test_nothing_is_said_outside_the_stated_days_before_the_end(node):
    said: list = []

    for day in (0, 1, 5, 10, 10.9):
        _scan(node, NOW + timedelta(days=day), said)

    assert said == [], "a 14-day certificate warned outside its last 3 days"


def test_inside_the_window_the_admin_is_warned_once_a_day(node):
    said: list = []
    for day in (11.1, 11.2, 11.9, 12.1, 12.5, 13.1, 13.2):
        _scan(node, NOW + timedelta(days=day), said)

    assert [level for level, _ in said] == ["warning", "warning", "critical"]
    assert "ends in 2 day(s)" in said[0][1] and "dbabrain mcp register" in said[0][1]
    assert "owner@example.com" in said[0][1]


def test_the_window_is_the_one_mcp_tools_json_states(node):
    said: list = []

    _scan(node, NOW + timedelta(days=8), said, warn_days=7)

    assert len(said) == 1 and "ends in 6 day(s)" in said[0][1]


def test_the_shipped_mcp_tools_json_states_the_window_and_a_node_without_one_is_told_which_file():
    shipped = Path(key_watch.__file__).resolve().parents[1] / "mcp" / "catalogue"
    assert key_watch.warn_days_of(shipped) >= 1
    # Until 2.3 a node with no mcp_tools.json was warned on the shipped file's days; now it is told what is missing.
    with pytest.raises(mcp_users.McpUsersError, match="mcp_tools.json"):
        key_watch.warn_days_of(Path("a-data-folder-with-no-mcp-tools-json"))


def test_a_window_that_cannot_be_read_is_said_critical_once_a_day(node):
    said: list = []
    for hours in (0, 1, 25):
        gate = KeyGate.for_scan(node.data, now=NOW + timedelta(hours=hours))
        key_watch.watch(node.data, gate, now=NOW + timedelta(hours=hours), push=lambda level, text: said.append(
            (level, text)), warn_unreadable="this node has no mcp_tools.json")

    about = [(level, text) for level, text in said if "certificate_warn_days" in text]
    assert [level for level, _ in about] == ["critical", "critical"] and "no mcp_tools.json" in about[0][1]


def test_a_restart_does_not_say_a_day_twice(node):
    said: list = []
    _scan(node, NOW + timedelta(days=12), said)

    _scan(node, NOW + timedelta(days=12, hours=2), said)  # the same files, as a new process finds them

    assert len(said) == 1


def test_a_record_that_cannot_be_read_is_moved_aside_and_said_never_taken_for_nothing_said(node):
    # Until 2.3 it read as {} in silence: a day's warning was said again and the try at dbabrain.dev made at once.
    record = key_watch.said_file(node.data)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("{not json", encoding="utf-8")
    said: list = []

    _scan(node, NOW + timedelta(days=12), said)

    assert said[0][0] == "critical" and "could not be read" in said[0][1] and "moved aside" in said[0][1]
    aside = list(record.parent.glob(f"{record.name}.unreadable-*"))
    assert len(aside) == 1 and aside[0].read_text(encoding="utf-8") == "{not json"
    assert len(said) == 2 and "ends in" in said[1][1], "the day's warning follows, on a new record"


def test_a_record_that_can_be_neither_read_nor_moved_aside_raises_naming_it(node, monkeypatch):
    record = key_watch.said_file(node.data)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("[]", encoding="utf-8")

    def refuse(self, _target):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(OSError, match="cannot be read .* nor moved aside"):
        _scan(node, NOW + timedelta(days=12), [])


def test_after_the_end_the_stop_is_said_every_day_and_a_restore_asked_for_stops_too(node):
    said: list = []
    for day in (14.2, 14.3, 15.2, 16.2):
        _scan(node, NOW + timedelta(days=day), said)

    assert [level for level, _ in said] == ["critical"] * 3
    assert all("STOPPED" in text and "expired at" in text and "a restore you ask for included" in text
               for _, text in said)
    assert not any("still runs" in text for _, text in said)


def test_dbabrain_dev_is_asked_every_quarter_of_the_contact_window_even_when_the_check_fails(node):
    tries: list[int] = []

    def check():
        tries.append(1)
        raise OSError("no route to host")

    said: list = []
    for minutes in (0, 5, 10, 14):
        _scan(node, NOW + timedelta(minutes=minutes), said, check=check)
    _scan(node, NOW + timedelta(minutes=15), said, check=check)

    assert len(tries) == 2, "one try per N/4 seconds (900 s of a 3600 s window), not one per scan"


def test_a_certificate_carrying_no_contact_window_asks_nothing_and_the_stop_names_register(node, monkeypatch):
    # A certificate signed before dbabrain.dev put N into it: no N to ask by (contact_seconds_here answers None).
    node.signer.held["certificate"] = node.signer.certificate(issued=NOW, contact=NO_CONTACT)
    tries: list[int] = []
    said: list = []

    gate = _scan(node, NOW, said, check=lambda: tries.append(1), contact=None)

    assert tries == [] and gate.standing.state == "invalid"
    assert said and "STOPPED" in said[-1][1] and "contact window" in said[-1][1]
    assert "dbabrain mcp register" in said[-1][1] and "contact-set" not in said[-1][1]


def test_an_unreachable_dbabrain_dev_is_no_answer_and_the_kept_one_ages_out(node):
    """Until 2.3 the last answer stood while dbabrain.dev could not be reached; now the kept signed status holds only
    N seconds from when dbabrain.dev made it - then the features stop, said."""
    def unreachable():
        raise OSError("no route to host")

    said: list = []
    assert _scan(node, NOW + timedelta(seconds=CONTACT_SECONDS), said, check=unreachable).standing.state == "active"
    late = _scan(node, NOW + timedelta(seconds=CONTACT_SECONDS + 1), said, check=unreachable)

    assert late.standing.state == "contact"
    assert said and "STOPPED" in said[-1][1] and "last confirmed by dbabrain.dev" in said[-1][1]


def test_a_revocation_learnt_by_the_check_is_used_by_that_scan(node):
    when = NOW + timedelta(days=1)

    def revoked():
        keep_status(node.data, node.signer, passphrase=PASSPHRASE, checked=when, state="revoked")

    said: list = []
    gate = _scan(node, when, said, check=revoked)

    assert gate.standing.state == "revoked"
    assert said and "STOPPED" in said[-1][1] and "was revoked" in said[-1][1]


def test_a_node_without_a_certificate_is_not_told_every_day(tmp_path, monkeypatch):
    from dbabrain.db import node_certificate

    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    data = tmp_path / "data"
    data.mkdir()
    # A store that opens and holds no registration (2.3: a store that does not open is a refusal, said - not this).
    monkeypatch.setattr(node_certificate, "store_facts", lambda *_a, **_k: {
        "held": node_certificate.Held(node_id="n-1"), "users": [], "admin_level": 100})
    said: list = []
    checked: list = []

    for day in range(3):
        _scan(types.SimpleNamespace(data=data, signer=None), NOW + timedelta(days=day), said,
              check=lambda: checked.append(1))

    assert said == [] and checked == []
