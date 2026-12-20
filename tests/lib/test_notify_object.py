"""The shared `notify` object: who gets told about a unit of work, and where.

Covers both apps that carry it — backup_restore entries/sub-jobs and SQL targets — because
the point of the object is that they behave identically.

`notify` is a common config object like `time_window` — one shape (`dbabrain/common/notify.py`)
that every app's entries carry, not a convention each app invents. It answers two questions
per entry: report every run, and report failures — each with an enable flag, a level, and an
optional explicit chat.

Two layers meet in `notify_route.notify_chat_id`, and the order matters: the **node** decides
whether a level may alert at all; the entry's `notify` object narrows that. An entry can go
quiet or point somewhere else — never switch on a level the node switched off.
"""

import json
import sqlite3

import pytest

from dbabrain.backup_restore.config import BACKUP_RESTORE_NOTIFY_DEFAULTS, parse_backup_restore_notify
from dbabrain.backup_restore.events import emit_backup_restore_event
from dbabrain.lib import telegram_route as app_client
from dbabrain.lib import notify_route
from dbabrain.lib.notify import NotifyConfig, NotifyConfigError, NotifyRule, parse_notify_config
from conftest import shipped_config


class _Config:
    def __init__(self, sqlite_path):
        self.sqlite_path = str(sqlite_path)


    @property
    def store(self):
        """SQLite store declaration matching this fake's sqlite_path (see dbabrain.lib.config)."""
        from dbabrain.lib.config import SqliteStoreConfig, StoreConfig
        from pathlib import Path as _Path

        return StoreConfig(sqlite=SqliteStoreConfig(path=_Path(str(self.sqlite_path))))

#: The node these tests assume: every standard level alerts, each to its own group.
NODE_CHATS = {"logging": "-100LOG", "warning": "-100WARN", "error": "-100ERR", "critical": "-100CRIT"}


def resolve(level, notify=None, *, chats=None):
    """The policy call, with the node's answer handed in - common fetches nothing now."""
    chats = NODE_CHATS if chats is None else chats
    route = {"enabled": bool(chats), "alert": level in chats, "chat_id": chats.get(level, "")}
    return notify_route.resolve_chat_id(level, notify, route=route, groups=chats)


@pytest.fixture()
def node(monkeypatch):
    """A node where logging/warning/error/critical all alert, each to its own group.

Only the app's client is stubbed: ``common`` fetches nothing any more, so there is nothing
    to stub there. Missing this stub is not a quiet failure - the test reaches the real Telegram
    config and asserts against a live chat id.
    """
    chats = dict(NODE_CHATS)

    def _route(level, use_cache=True):
        return {"enabled": True, "alert": level in chats, "chat_id": chats.get(level, "")}

    monkeypatch.setattr(app_client, "telegram_route", _route)
    monkeypatch.setattr(app_client, "telegram_groups", lambda **_: dict(chats))
    return chats


# ---------------------------------------------------------------------------
# The shape, and the legacy spellings it has to keep reading
# ---------------------------------------------------------------------------
def test_the_object_is_read_out_of_an_entry_the_way_time_window_is():
    """Same call shape as parse_time_window_config: hand it the entry, get the object."""
    entry = {
        "backup_id": "B1",
        "notify": {
            "logging_on_run": {"enabled": False, "telegram_chat": "logging", "chat_id": ""},
            "alert_on_error": {"enabled": True, "telegram_chat": "error", "chat_id": "-100DBA"},
        },
    }

    config = parse_notify_config(entry, context="backups[0]")

    assert config.logging_on_run.enabled is False
    assert config.alert_on_error.enabled is True
    assert config.alert_on_error.chat_id == "-100DBA"


def test_an_empty_object_means_the_callers_defaults():
    """`"notify": {}` is valid and says nothing — so an app that notifies by default still
    does, and one that does not still does not."""
    quiet_app = NotifyConfig(logging_on_run=NotifyRule(enabled=False),
                             alert_on_error=NotifyRule(enabled=False))

    assert parse_notify_config({"notify": {}}, defaults=quiet_app) == quiet_app
    assert parse_notify_config({}, defaults=BACKUP_RESTORE_NOTIFY_DEFAULTS) == BACKUP_RESTORE_NOTIFY_DEFAULTS


def test_the_sql_targets_spelling_is_still_read():
    """sql_targets.json carries the two rules at the top level of an entry, not nested under
    `notify`. Those files are in production; both spellings normalize to one object."""
    entry = {
        "sql_id": 8,
        "logging_on_run": {"enabled": True, "telegram_chat": "logging", "chat_id": ""},
        "alert_on_error": {"enabled": True, "telegram_chat": "error", "chat_id": ""},
    }

    config = parse_notify_config(entry, context="sql_targets[0]")

    assert config.logging_on_run.enabled and config.logging_on_run.telegram_chat == "logging"
    assert config.alert_on_error.enabled and config.alert_on_error.telegram_chat == "error"


def test_the_boolean_spelling_is_still_read():
    config = parse_notify_config({"logging_on_run": True, "alert_on_error": False},
                                 defaults=NotifyConfig(
                                     logging_on_run=NotifyRule(enabled=False, telegram_chat="logging"),
                                     alert_on_error=NotifyRule(enabled=False, telegram_chat="error")))

    assert config.logging_on_run == NotifyRule(enabled=True, telegram_chat="logging")
    assert config.alert_on_error == NotifyRule(enabled=False, telegram_chat="error")


def test_a_nested_rule_wins_over_the_legacy_top_level_one():
    entry = {"logging_on_run": True, "notify": {"logging_on_run": {"enabled": False}}}

    assert parse_notify_config(entry).logging_on_run.enabled is False


def test_a_typo_is_rejected_at_parse_time():
    """It would otherwise parse cleanly and silently do nothing."""
    with pytest.raises(NotifyConfigError, match="unknown key\\(s\\) loging_on_run"):
        parse_notify_config({"notify": {"loging_on_run": {"enabled": False}}}, context="backups[0]")
    with pytest.raises(NotifyConfigError, match="telegram_chat must be one of"):
        parse_notify_config({"notify": {"alert_on_error": {"telegram_chat": "urgent"}}})


def test_a_level_the_config_defines_is_accepted(monkeypatch):
    """A group added with notify_level: "sla" defines that level. Requiring a code edit to
    use it would mean an image rebuild per group — and a config rejected until then."""
    from dbabrain.lib import notify

    monkeypatch.setattr(notify, "known_chat_levels", lambda: notify.NOTIFY_CHAT_LEVELS + ("sla",))
    rule = parse_notify_config({"notify": {"alert_on_error": {"telegram_chat": "sla"}}}).alert_on_error
    assert rule.telegram_chat == "sla"
    assert rule.resolve_chat_id({"sla": "-100000002", "error": "-1"}) == "-100000002"


def test_known_levels_include_the_ones_this_deployment_configured():
    from dbabrain.lib.notify import NOTIFY_CHAT_LEVELS, known_chat_levels

    levels = known_chat_levels()
    assert set(NOTIFY_CHAT_LEVELS) <= set(levels)  # standard levels always available
    assert len(set(levels)) == len(levels)  # no duplicates when config repeats a standard level


# ---------------------------------------------------------------------------
# Severity -> rule
# ---------------------------------------------------------------------------
def test_a_severity_maps_to_the_rule_that_governs_it():
    """Apps emit by severity, not by rule name, so the mapping is made once in lib: a warning is its own
    rule (2026-12-18) - a scrub's unreachable host warned 46 times into the chat that carries the failures."""
    config = NotifyConfig(alert_on_warning=NotifyRule(enabled=False), alert_on_error=NotifyRule(enabled=True))

    assert config.rule_for_level("logging") is config.logging_on_run
    assert config.rule_for_level("warning") is config.alert_on_warning
    for level in ("error", "critical"):
        assert config.rule_for_level(level) is config.alert_on_error, level


def test_a_config_built_without_a_warning_rule_warns_where_it_fails():
    """A caller's defaults written with two rules keep meaning what they meant: a warning went by
    alert_on_error until 2026-12-18."""
    error = NotifyRule(enabled=True, telegram_chat="error_backup")

    assert NotifyConfig(alert_on_error=error).alert_on_warning == error


def test_an_object_that_states_no_warning_rule_is_read_on_its_own_failure_rule():
    """What it ran on, never a value chosen for it - check-objects names it, upgrade-config writes it."""
    parsed = parse_notify_config({"notify": {"logging_on_run": False,
                                             "alert_on_error": {"enabled": True, "telegram_chat": "error"}}})

    assert parsed.alert_on_warning == parsed.alert_on_error == NotifyRule(enabled=True, telegram_chat="error")


def test_a_stated_warning_rule_is_its_own():
    parsed = parse_notify_config({"notify": {"alert_on_warning": {"enabled": False, "telegram_chat": "warning"},
                                             "alert_on_error": {"enabled": True, "telegram_chat": "error"}}})

    assert parsed.alert_on_warning == NotifyRule(enabled=False, telegram_chat="warning")
    assert parsed.alert_on_error == NotifyRule(enabled=True, telegram_chat="error")


# ---------------------------------------------------------------------------
# Node gate vs entry narrowing
# ---------------------------------------------------------------------------
def test_with_no_notify_object_the_node_decides_alone(node):
    assert resolve("logging", None) == "-100LOG"
    assert resolve("error", None) == "-100ERR"


def test_the_default_object_routes_exactly_like_no_object_at_all(node):
    """Adding `notify` to a config must be a no-op until a rule is actually set — otherwise
    every existing entry silently changes destination the day the object is introduced."""
    default = BACKUP_RESTORE_NOTIFY_DEFAULTS

    for level in ("logging", "warning", "error", "critical"):
        assert resolve(level, default) == resolve(level, None), level


def test_a_disabled_rule_sends_nothing(node):
    quiet_runs = NotifyConfig(logging_on_run=NotifyRule(enabled=False),
                              alert_on_error=NotifyRule(enabled=True))

    assert resolve("logging", quiet_runs) == ""
    # ...and the failure path on the same entry is untouched.
    assert resolve("error", quiet_runs) == "-100ERR"


def test_a_rule_can_redirect_to_another_level_or_an_explicit_chat(node):
    to_level = NotifyConfig(alert_on_error=NotifyRule(enabled=True, telegram_chat="warning"))
    to_chat = NotifyConfig(alert_on_error=NotifyRule(enabled=True, chat_id="-100DBA"))

    assert resolve("error", to_level) == "-100WARN"
    assert resolve("error", to_chat) == "-100DBA"


def test_an_entry_cannot_switch_on_a_level_the_node_switched_off():
    """Otherwise a per-entry block becomes a way to leak messages out of a muted node."""
    loud = NotifyConfig(alert_on_error=NotifyRule(enabled=True, chat_id="-100DBA"))

    assert resolve("error", loud, chats={}) == ""


# ---------------------------------------------------------------------------
# No inheritance: a backup job's rules are its own (1.518, each field in one place)
# ---------------------------------------------------------------------------
def test_a_backup_job_reads_its_own_rules_and_no_entrys():
    """A job used to inherit its entry's rules and override them rule by rule; since 1.518 an entry's
    notify is never read - upgrade-config writes it into each job, and one left on the entry is
    refused in the job's run (tests/backup_restore/test_each_backup_field_is_stated_in_one_place.py)."""
    import inspect

    assert "inherit" not in inspect.signature(parse_backup_restore_notify).parameters
    job = parse_backup_restore_notify({"notify": {"logging_on_run": {"enabled": False}}}, context="job")
    assert job.logging_on_run.enabled is False


# ---------------------------------------------------------------------------
# End to end through the emitter
# ---------------------------------------------------------------------------
def test_a_silenced_job_queues_no_message_but_is_still_recorded(tmp_path, node):
    """Silence is an alerting choice, not a logging one."""
    config = _Config(tmp_path / "runtime.sqlite")

    emit_backup_restore_event(
        app_config=config, command="backup", phase="START", level="logging",
        message="ACME_PG_LAB01_PRIMARY/wal started.",
        metadata={"backup_id": "ACME_PG_LAB01_PRIMARY", "job": "wal"},
        notify=NotifyConfig(logging_on_run=NotifyRule(enabled=False)),
    )

    with sqlite3.connect(str(config.sqlite_path)) as conn:
        assert conn.execute("SELECT count(*) FROM telegram_send_messages").fetchone()[0] == 0
        message, metadata = conn.execute(
            "SELECT message, metadata_json FROM job_runs ORDER BY log_id DESC LIMIT 1"
        ).fetchone()
    assert "backup_id=ACME_PG_LAB01_PRIMARY" in message
    assert json.loads(metadata)["backup_id"] == "ACME_PG_LAB01_PRIMARY"


def test_a_failure_on_that_same_job_still_alerts(tmp_path, node):
    """Silencing the routine chatter must not silence the thing worth waking up for."""
    config = _Config(tmp_path / "runtime.sqlite")

    emit_backup_restore_event(
        app_config=config, command="backup", phase="ERROR", level="error",
        message="Backup ACME_PG_LAB01_PRIMARY/wal finished: error (exit 1)",
        metadata={"backup_id": "ACME_PG_LAB01_PRIMARY", "job": "wal"},
        notify=NotifyConfig(logging_on_run=NotifyRule(enabled=False),
                            alert_on_error=NotifyRule(enabled=True)),
    )

    with sqlite3.connect(str(config.sqlite_path)) as conn:
        chat_id, text = conn.execute(
            "SELECT tlgchat_id, message_text FROM telegram_send_messages ORDER BY send_tlgmsg_id DESC LIMIT 1"
        ).fetchone()
    assert str(chat_id) == "-100ERR"
    assert "backup_id=ACME_PG_LAB01_PRIMARY" in text


# ---------------------------------------------------------------------------
# What the shipped config actually asks for
# ---------------------------------------------------------------------------
def test_frequent_backup_jobs_stay_quiet_and_every_job_still_alerts_on_failure(monkeypatch):
    """The operator's intent, per sub-job — expressed as the rule, not a list of job names:
    a job that runs a few times a day is worth a run message; one that runs every few minutes
    (archivelog, WAL, log) would drown the group. Failures stay on for all of them, which is
    the half that must never be switched off.

    The levels the file names are checked against the groups of the same installation: since 2026-12-14 the estate's
    failures go to `error_backup`, a level its own `telegram_groups.json` defines and the suite's isolated config does
    not - read against that, every job was refused before the rule was looked at."""
    from dbabrain.backup_restore.backup import load_backup_jobs
    from dbabrain.lib import notify

    groups = json.loads(shipped_config("telegram_groups.json").read_text(encoding="utf-8")).get("telegram_groups") or []
    levels = {str(g.get(field) or "").strip().lower() for g in groups
              for field in ("notify_level", "source_notify_level")} - {""}
    monkeypatch.setattr(notify, "known_chat_levels",
                        lambda: notify.NOTIFY_CHAT_LEVELS + tuple(sorted(levels - set(notify.NOTIFY_CHAT_LEVELS))))

    HOURLY = 3600
    jobs = load_backup_jobs(shipped_config("restore_config.json"))
    assert jobs, "expected backup jobs in the shipped config"

    for job in jobs:
        if not job.active:
            # A switched-off job sends nothing either way; its notify is what it will send when it
            # is switched back on, which is the operator's to set then (OCLOUD_ORA_DB, off since July).
            continue
        interval = job.time_window.repeat_interval or 0
        frequent = 0 < interval <= HOURLY
        assert job.notify.logging_on_run.enabled is not frequent, (
            f"{job.label} runs every {interval}s; "
            f"logging_on_run should be {'off' if frequent else 'on'}"
        )
        assert job.notify.alert_on_error.enabled is True, job.label


def test_sql_targets_carry_the_object_and_not_the_legacy_spelling():
    """The two rules are nested under `notify`, like `time_window` beside them. Both files
    are read by the same parser; keeping half of one in the old spelling is how a shared
    convention quietly stops being one."""
    raw = json.loads(shipped_config("sql_targets.json").read_text(encoding="utf-8"))
    entries = raw["sql_targets"]

    assert entries, "expected SQL targets in the shipped config"
    for entry in entries:
        assert "notify" in entry, entry.get("sql_id")
        assert set(entry["notify"]) == {"logging_on_run", "alert_on_warning", "alert_on_error"}, entry.get("sql_id")
        # No entry still carries the rules at the top level.
        assert "logging_on_run" not in entry and "alert_on_error" not in entry, entry.get("sql_id")


def test_a_newly_added_sql_task_is_written_in_the_canonical_form(tmp_path, monkeypatch):
    """Otherwise the file drifts back to the legacy spelling one `add-sql` at a time."""
    from dbabrain.common import config_admin

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "sql_targets.json").write_text(json.dumps({"sql_targets": []}), encoding="utf-8")
    (data_dir / "sql_commands.json").write_text(json.dumps({"sql_commands": []}), encoding="utf-8")

    config_admin.add_sql_task(
        data_dir=data_dir,
        tool_root=tmp_path,
        server_id="ACME-192-0-2-250",
        db_type="sqlserver",
        service_name="APPDB-PROD",
        instance_name="APPDB",
        credential_name="cred",
        sql_name="Nightly cleanup",
        sql_text="SELECT 1;",
    )

    entry = json.loads((data_dir / "sql_targets.json").read_text(encoding="utf-8"))["sql_targets"][0]
    assert set(entry["notify"]) == {"logging_on_run", "alert_on_warning", "alert_on_error"}
    # Its warnings go where its failures go, as they did before the rule had a name of its own.
    assert entry["notify"]["alert_on_warning"] == entry["notify"]["alert_on_error"]
    assert "logging_on_run" not in entry and "alert_on_error" not in entry


# ---------------------------------------------------------------------------
# upgrade-config notify-warning (2026-12-18)
# ---------------------------------------------------------------------------
def test_the_upgrade_writes_each_objects_own_failure_rule_as_its_warning_rule():
    from dbabrain.lib.earlier_defaults import state_warning_rules

    error_backup = {"enabled": True, "telegram_chat": "error_backup", "chat_id": ""}
    quiet = {"enabled": False, "telegram_chat": "", "chat_id": ""}
    document = {"backup_restore": {
        "backups": [{"jobs": [{"notify": {"logging_on_run": dict(quiet), "alert_on_error": dict(error_backup)}}]}],
        "restores": [{"notify": {"logging_on_run": dict(quiet), "alert_on_error": dict(quiet)}}]}}

    changes, conflicts = state_warning_rules(document)

    assert conflicts == []
    assert [change["where"] for change in changes] == ["backup_restore.backups[0].jobs[0].notify",
                                                       "backup_restore.restores[0].notify"]
    job = document["backup_restore"]["backups"][0]["jobs"][0]["notify"]
    assert job["alert_on_warning"] == error_backup and job["alert_on_warning"] is not job["alert_on_error"]
    assert list(job) == ["logging_on_run", "alert_on_warning", "alert_on_error"]
    assert document["backup_restore"]["restores"][0]["notify"]["alert_on_warning"] == quiet


def test_the_upgrade_names_the_rules_lib_notify_reads():
    """Spelled twice - the upgrade may not import lib.notify (R09) - and held to each other here."""
    from dbabrain.lib import earlier_defaults, notify

    assert (earlier_defaults.NOTIFY_WARNING_RULE, earlier_defaults.NOTIFY_WARNING_RAN_ON) == (
        notify.WARNING_RULE, notify.WARNING_RAN_ON)


def test_the_upgrade_leaves_a_stated_warning_rule_alone_and_runs_again_to_nothing():
    from dbabrain.lib.earlier_defaults import state_warning_rules

    stated = {"sql_targets": [{"notify": {"alert_on_warning": {"enabled": False, "telegram_chat": "warning"},
                                          "alert_on_error": {"enabled": True, "telegram_chat": "error"}}}]}
    before = json.loads(json.dumps(stated))

    assert state_warning_rules(stated) == ([], []) and stated == before


def test_an_object_with_no_failure_rule_to_copy_is_a_conflict_and_nothing_is_chosen_for_it():
    from dbabrain.lib.earlier_defaults import state_warning_rules

    document = {"sql_targets": [{"notify": {"logging_on_run": {"enabled": True, "telegram_chat": "sql"}}}]}

    changes, conflicts = state_warning_rules(document)

    assert changes == [] and [item["where"] for item in conflicts] == ["sql_targets[0].notify"]
    assert "alert_on_warning" not in document["sql_targets"][0]["notify"]


def test_the_upgrade_step_writes_a_node_s_files_and_a_conflict_holds_its_file(tmp_path):
    from dbabrain.common import config_upgrade

    rule = {"enabled": True, "telegram_chat": "error_sql", "chat_id": ""}
    (tmp_path / "sql_targets.json").write_text(json.dumps(
        {"sql_targets": [{"notify": {"logging_on_run": dict(rule), "alert_on_error": dict(rule)}}]}), encoding="utf-8")
    (tmp_path / "restore_config.json").write_text(json.dumps({"backup_restore": {"restores": [
        {"notify": {"logging_on_run": dict(rule)}}]}}), encoding="utf-8")

    planned = config_upgrade._notify_warning(tmp_path, dry_run=True, before_write=lambda _path: None)
    assert {item["file"]: (item["records_changed"], len(item["conflicts"]), item["written"]) for item in planned} == {
        "sql_targets.json": (1, 0, False), "restore_config.json": (0, 1, False)}

    written = config_upgrade._notify_warning(tmp_path, dry_run=False, before_write=lambda _path: None)
    assert {item["file"]: item["written"] for item in written} == {"sql_targets.json": True,
                                                                     "restore_config.json": False}
    target = json.loads((tmp_path / "sql_targets.json").read_text(encoding="utf-8"))["sql_targets"][0]
    assert target["notify"]["alert_on_warning"] == rule
    assert "notify-warning" in config_upgrade.STEPS
