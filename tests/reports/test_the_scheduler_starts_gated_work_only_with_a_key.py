"""Without a valid registration certificate the scheduler starts no reports and no backups - and keeps the rest.

1.0.0 (K4) wrote this for the dbabrain key; since 2.3 the node's registration certificate decides (the operator,
2026-12-17: *a node not registered does not run them at all*, whatever key it holds), and the key only links the
node (the scheduled ``mcp connect``). What each test proved for the key it proves for the certificate.

The operator, 2026-11-21 (translated): *without a key dbabrain still does the metrics, but no reports, no backup /
restore*; 2026-12-17: *no exceptions, no fallback* - the metric alerts are scheduled reports, and they need the
certificate as every report does (from 1.478 to 2.2 they ran without one, the one report let through). Two ways that
goes wrong, and both are held here:

* too far: a node with no certificate that also stops collecting metrics has lost the free half of the tool - so a
  command that needs none is never even asked about;
* too loud, or too quiet: a skipped command is logged each scan like a closed window, and said on Telegram ONCE (a
  state, not a failure); a restore a person asks for stops as a scheduled one does; and a gate that cannot be read
  refuses every gated command - it never lets one through.

The hand-run door is the same rule: `reports` refuses with exit 3 and the sentence that says how to renew the
certificate; `backup_restore` too, a restore by id included.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.db import node_certificate
from dbabrain.jobs import key_gate
from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib import secret_text

from tests.lib.test_a_node_certificate_opens_the_premium_features import keep_status, registered_node
from tests.lib.test_dbabrain_key import Signer

pytestmark = pytest.mark.real_key_gate

PASSPHRASE = "a-throwaway-passphrase-for-this-test-only"
NOW = datetime(2026, 12, 17, 8, tzinfo=timezone.utc)
REPORTS = "python -m dbabrain.reports.cli --config config.json run-scheduled"
BACKUPS = "python -m dbabrain.backup_restore.cli workflow --config config.json"
METRICS = "python -m dbabrain.metrics.cli --config config.json collect"


@pytest.fixture(autouse=True)
def _fresh_process():
    key_gate.forget_what_was_said()
    yield
    key_gate.forget_what_was_said()


@pytest.fixture
def node(tmp_path, monkeypatch):
    """A node whose store opens and holds no registration yet (2.3: the registration is a row of the store; a store
    that does not open is a refusal of its own, said - ``test_a_store_that_does_not_open_is_a_reason_not_a_crash``)."""
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(node_certificate, "store_facts", lambda *_a, **_k: {
        "held": node_certificate.Held(node_id="n-1"), "users": [], "admin_level": 100})
    return data


def _with_key(node, monkeypatch, *, issued=NOW, **token_fields):
    signer = Signer()
    monkeypatch.setattr(dk, "SIGNING_PUBLIC_KEYS", signer.keys)
    secret_text.set_secret_text(node, dk.KEY_REF, signer.token(issued=issued, **token_fields), key=PASSPHRASE)


def _registered(node, monkeypatch, *, issued=NOW, checked=NOW, **certificate):
    """Registered, with dbabrain.dev's ``active`` answer about the certificate signed at ``checked``."""
    signer = registered_node(node, monkeypatch, passphrase=PASSPHRASE, issued=issued, **certificate)
    keep_status(node, signer, passphrase=PASSPHRASE, checked=checked, cert_id=certificate.get("cert_id", "cert-1"))


def test_which_scheduled_command_needs_which_feature():
    assert dk.feature_of_command(REPORTS) == "reports"
    assert dk.feature_of_command(BACKUPS) == "backup_restore"
    assert dk.feature_of_command("python -m dbabrain.mcp.cli connect --wait-for-link") == dk.LINK_FEATURE
    assert dk.feature_of_command(METRICS) is None
    assert dk.feature_of_command("python -m dbabrain.sla.cli validate") is None
    assert dk.feature_of_command("python -m dbabrain.telegram.cli run-workflow") is None
    assert dk.feature_of_command("python -m dbabrain.webhost.cli serve") is None


def test_with_no_certificate_metrics_start_and_reports_and_backups_do_not(node):
    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    assert gate.decide(METRICS, requested=False) is None
    assert gate.decide(REPORTS, requested=False)[1].allowed is False
    assert gate.decide(BACKUPS, requested=False)[1].allowed is False


def test_with_a_valid_certificate_everything_starts(node, monkeypatch):
    _registered(node, monkeypatch)
    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    assert gate.decide(REPORTS, requested=False)[1].allowed
    assert gate.decide(BACKUPS, requested=False)[1].allowed


def test_a_valid_key_alone_starts_no_report_and_no_backup_and_still_links(node, monkeypatch):
    _with_key(node, monkeypatch)
    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    assert gate.decide(REPORTS, requested=False)[1].allowed is False
    assert gate.decide(BACKUPS, requested=False)[1].allowed is False
    assert gate.decide("python -m dbabrain.mcp.cli connect --wait-for-link", requested=False)[1].allowed


def test_after_the_certificate_ends_a_requested_run_starts_no_more_than_a_scheduled_one(node, monkeypatch):
    # The operator, 2026-12-17: a restore a person asks for is blocked too (1.0.0 - 2.2 let it go on, CRITICAL).
    _registered(node, monkeypatch)
    gate = key_gate.KeyGate.for_scan(node, now=NOW + timedelta(days=15))

    assert gate.decide(BACKUPS, requested=False)[1].allowed is False
    assert gate.decide(BACKUPS, requested=True)[1].allowed is False
    assert gate.decide(REPORTS, requested=True)[1].allowed is False


def test_a_store_that_does_not_open_is_a_reason_not_a_crash(node, monkeypatch):
    def closed(*_a, **_k):
        raise node_certificate.RegistrationNotKept("this node's registration in the store does not open with this "
                                                   "passphrase (InvalidToken)")

    monkeypatch.setattr(node_certificate, "store_facts", closed)

    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    assert gate.standing.state == "invalid" and "does not open with this passphrase" in gate.standing.reason
    assert gate.decide(METRICS, requested=False) is None


def test_a_reason_is_said_on_telegram_once_per_process(node):
    gate = key_gate.KeyGate.for_scan(node, now=NOW)
    said: list[tuple[str, str]] = []
    feature, decision = gate.decide(REPORTS, requested=False)

    for _scan in range(5):
        gate.say_once(feature, decision, lambda level, text: said.append((level, text)))

    assert len(said) == 1
    assert "dbabrain mcp register" in said[0][1]


def test_a_warning_is_not_said_by_the_gate_the_watch_says_it_once(node, monkeypatch):
    """2.87.111's first hour: the gate repeated the watch's warning for every gated command - four at once. A
    certificate inside its last days is let through without a word here; the watch warns once a day."""
    _registered(node, monkeypatch, issued=NOW - timedelta(days=13))
    gate = key_gate.KeyGate.for_scan(node, now=NOW)
    said: list = []

    for command in (REPORTS, BACKUPS):
        feature, decision = gate.decide(command, requested=False)
        assert decision.allowed and decision.level == "ok"
        gate.say_once(feature, decision, lambda level, text: said.append(text))

    assert said == []


def test_the_daemon_skips_a_gated_command_and_closes_a_request_for_it(node, monkeypatch):
    from dbabrain.jobs import daemon

    closed: list[tuple[int, str]] = []
    pushed: list[str] = []
    events: list[tuple[str, dict]] = []

    class _Requests:
        def mark_done(self, request_id, *, note=""):
            closed.append((request_id, note))

    monkeypatch.setattr(daemon, "_run_request_store", lambda _store: _Requests())
    monkeypatch.setattr(daemon, "_push_daemon_telegram", lambda **kwargs: pushed.append(kwargs["message"]))
    monkeypatch.setattr(daemon, "log_app_event", lambda _logger, name, **fields: events.append((name, fields)))
    monkeypatch.setattr(daemon, "app_command_metadata", lambda _command, **extra: dict(extra))
    command = daemon.AppCommand(
        app_command_id="APP-SRE", app_code="APP-SRE", app_name="sre",
        display_name="SRE checks", log_scope="sre", working_dir="tools/dbabrain",
        command_text="python -m dbabrain.sre.cli --config config.json run-due",
        time_window=None, active=True)
    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    started = daemon._key_allows(gate, command, store=object(), logger=None, requested={"request_id": 7})

    assert started is False
    assert closed and closed[0][0] == 7 and "registration certificate" in closed[0][1]
    assert [name for name, _ in events] == ["app.daemon.command.skip_key"]
    assert len(pushed) == 1 and pushed[0].startswith("SRE checks: ")


def test_a_skip_names_what_refused_it_the_certificate_for_a_feature_and_the_key_for_the_link(node, monkeypatch):
    """Since 2.3 a reports, backup or SRE skip is the node's registration certificate's; until 2026-12-17 every skip
    logged `reason=dbabrain_key`, and sent its reader to the key. The link alone is still the key's."""
    from dbabrain.jobs import daemon

    events: list[dict] = []
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(daemon, "_push_daemon_telegram", lambda **kwargs: notes.append((kwargs["note"],
                                                                                       kwargs["source_id"])))
    monkeypatch.setattr(daemon, "log_app_event", lambda _logger, name, **fields: events.append(fields))
    monkeypatch.setattr(daemon, "app_command_metadata", lambda _command, **extra: dict(extra))
    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    for code, text in (("APP-REPORTS", REPORTS), ("APP-MCP-CONNECT", "python -m dbabrain.mcp.cli connect")):
        command = daemon.AppCommand(app_command_id=code, app_code=code, app_name=code, display_name=code,
                                    log_scope="x", working_dir="tools/dbabrain", command_text=text,
                                    time_window=None, active=True)
        assert daemon._key_allows(gate, command, store=object(), logger=None, requested=None) is False

    assert [(event["feature"], event["reason"]) for event in events] == [
        ("reports", "node_certificate"), (dk.LINK_FEATURE, "dbabrain_key")]
    assert notes == [("node certificate", "node_certificate"), ("dbabrain key", "dbabrain_key")]


def test_the_reports_door_on_a_node_never_registered_says_how_and_exits_3(node, monkeypatch, capsys):
    """The report asked for was not built, and 0 said it was (2.10.0.28). A metrics-only install is a correct one all the
    same: its scheduler does not start such a command."""
    from dbabrain.reports import cli as reports_cli

    monkeypatch.setenv("DBABRAIN_DATA_DIR", str(node))

    code = reports_cli.main(["--config", "config.json", "inventory-workflow"])

    assert code == dk.EXIT_NEEDS_KEY
    assert "dbabrain mcp register" in capsys.readouterr().err


def test_the_reports_door_after_the_certificate_expired_exits_3(node, monkeypatch, capsys):
    from dbabrain.reports import cli as reports_cli

    _registered(node, monkeypatch, issued=datetime.now(timezone.utc) - timedelta(days=30))
    monkeypatch.setenv("DBABRAIN_DATA_DIR", str(node))

    code = reports_cli.main(["--config", "config.json", "inventory-workflow"])

    assert code == dk.EXIT_NEEDS_KEY
    err = capsys.readouterr().err
    assert "expired at" in err and "dbabrain mcp register" in err


# 1.478 (the operator, 2026-11-30) let the metric alerts run without a key; 2.3 (the operator, 2026-12-17: no
# exceptions) ends it - the alerts are reports, and they wait for the certificate with the rest.

def test_with_no_certificate_the_daemon_starts_no_reports_command_not_even_for_its_alerts(node, monkeypatch):
    from dbabrain.jobs import daemon

    pushed: list[str] = []
    events: list[str] = []
    monkeypatch.setattr(daemon, "_push_daemon_telegram", lambda **kwargs: pushed.append(kwargs["message"]))
    monkeypatch.setattr(daemon, "log_app_event", lambda _logger, name, **fields: events.append(name))
    monkeypatch.setattr(daemon, "app_command_metadata", lambda _command, **extra: dict(extra))
    command = daemon.AppCommand(
        app_command_id="APP-REPORTS-CREATE", app_code="APP-REPORTS-CREATE", app_name="reports",
        display_name="Reports", log_scope="reports", working_dir="tools/dbabrain", command_text=REPORTS,
        time_window=None, active=True)
    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    started = [daemon._key_allows(gate, command, store=object(), logger=None, requested=None) for _ in range(3)]

    assert started == [False, False, False]
    assert events == ["app.daemon.command.skip_key"] * 3
    assert len(pushed) == 1 and "dbabrain mcp register" in pushed[0] and "alerts still run" not in pushed[0]


def test_with_no_certificate_run_scheduled_runs_no_report_not_even_an_alert(node, monkeypatch, capsys):
    from dbabrain.reports import cli as reports_cli

    monkeypatch.setenv("DBABRAIN_DATA_DIR", str(node))
    ran: list[int] = []
    args = reports_cli.parse_args(["--config", "config.json", "run-scheduled"])
    monkeypatch.setattr(reports_cli, "parse_args", lambda _argv: args)
    args.report_function = lambda **_k: ran.append(1) or {"evaluated": 0}

    code = reports_cli.main(["--config", "config.json", "run-scheduled"])

    assert code == dk.EXIT_NEEDS_KEY and ran == []
    err = capsys.readouterr().err
    assert "dbabrain mcp register" in err and "metric alerts run" not in err


def test_run_scheduled_takes_no_list_of_reports_let_through():
    import inspect

    from dbabrain.reports import metrics_reports

    assert "only_report_codes" not in inspect.signature(metrics_reports.run_scheduled_reports).parameters
    assert not hasattr(dk, "carries_the_alerts") and not hasattr(dk, "ALERT_REPORTS")


def test_a_gate_that_cannot_be_read_refuses_every_gated_command_and_starts_the_free_ones(node):
    # Until 2.3 a gate the daemon could not build was None - and None let every command through.
    gate = key_gate.KeyGate.unreadable("the secret store did not open (InvalidToken)")

    for command in (REPORTS, BACKUPS, "python -m dbabrain.mcp.cli connect --wait-for-link"):
        feature, decision = gate.decide(command, requested=False)
        assert not decision.allowed and "did not open" in decision.sentence, feature
    assert gate.decide(METRICS, requested=False) is None


def test_a_certificate_dbabrain_dev_has_not_confirmed_within_the_window_starts_nothing(node, monkeypatch):
    _registered(node, monkeypatch, checked=NOW - timedelta(hours=2))
    gate = key_gate.KeyGate.for_scan(node, now=NOW)

    feature, decision = gate.decide(BACKUPS, requested=False)
    assert not decision.allowed and "last confirmed by dbabrain.dev" in decision.sentence


@pytest.mark.parametrize("command", ["restore-by-id", "restore-latest", "restore-workflow", "backup", "backup-add",
                                     "restore-add"])
def test_a_restore_by_hand_is_refused_at_the_door_without_a_certificate(node, monkeypatch, capsys, command):
    # The operator, 2026-12-17: *block it too* - no run of backup / restore passes without the certificate.
    from dbabrain.backup_restore import cli as backup_cli

    monkeypatch.setattr(backup_cli, "parse_args", lambda _argv: argparse.Namespace(command=command, key=None,
                                                                                    key_base64=None, request="{}"))
    monkeypatch.setenv("DBABRAIN_DATA_DIR", str(node))
    # 2.10.0.28: it ended with 0, and a script that registered an entry this way went on believing that it had.
    assert backup_cli.main([command]) == dk.EXIT_NEEDS_KEY
    err = capsys.readouterr().err
    assert "registration certificate" in err and "dbabrain mcp register" in err and "goes on" not in err


def test_the_commands_that_only_read_the_catalog_are_not_held_at_the_door():
    from dbabrain.backup_restore import cli as backup_cli

    assert {"list-backups", "list-restores", "certificates"} <= backup_cli.READ_ONLY_COMMANDS
    assert not {"restore-by-id", "restore-latest", "restore-workflow", "backup"} & backup_cli.READ_ONLY_COMMANDS
