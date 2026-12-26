"""What a person asks of the scheduler lease: who schedules, hand it over, this node is gone.

Three `db.cli` commands came with the lease (2.7.0.20), each a JSON object in and the one envelope out:

- `scheduler-status` - read only. The sentence it answers is what `node-status`, `control
  worker-status` and the console's first page show, so a standby never looks like a daemon that does
  nothing for no reason.
- `scheduler-handover` - what a rolling upgrade does first. Nothing stops when it is asked: the holder
  schedules until the node asked takes the lease, in one statement, so there is no moment without a
  scheduler and none with two. An ask the node never takes lapses and changes nothing; it can be
  withdrawn.
- `scheduler-node-gone` - **the one way a run of another node is ever closed.** No age and no lost
  lease proves that a backup on a machine this node cannot see has stopped; a person who looked can.
  So it shows first what it would close, takes a reason and `confirm`, and refuses outright while
  that node still reports: closing a live node's run is how the next scan starts the same backup a
  second time. Rows are ended by UPDATE - nothing in the run history is deleted.

**The backup catalog's runs are among the runs.** A restore, copy or offload run is a row of the
catalog, not of `job_runs`, and an earlier run of an entry that is still open refuses the next one. A
node that is gone and left one open would hold that entry for good unless "gone" closes it too - so
the status counts it, "gone" ends it through the catalog's own writer, and a catalog that cannot be
read stops "gone" before anything is changed: a node marked gone with a run nobody listed is the
entry that never runs again with nothing saying why.

Held on a temporary SQLite store whose clock the test moves; no process is started.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dbabrain.db import DbaBrainStore, cli, node_status, scheduler_commands
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.job_runs import JobRun
from dbabrain.lib import scheduler_lease as rule

SETTINGS = rule.LeaseSettings(lease_seconds=60, renew_seconds=10, handover_wait_seconds=1800,
                              service_leave_seconds=120)


def _at(store, moment: str) -> None:
    store.scheduler_now_sql = f"'{moment}'"


@pytest.fixture
def store(tmp_path):
    made = DbaBrainStore(tmp_path / "dbabrain.sqlite")
    _at(made, "2026-12-22T03:00:00Z")
    return made


@pytest.fixture
def config(tmp_path):
    """This tool root is node-a: its daemon wrote the identity, the commands only read it."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "node_identity").write_text("node-a\n", encoding="utf-8")
    return SimpleNamespace(runtime_dir=runtime, store=SimpleNamespace(scheduler_lease=SETTINGS))


def _node(store, node, *, host=None):
    store.scheduler_node_register(node=node, host=host or f"host-of-{node}", pid=1, instance=f"i-{node}",
                                  version="2.7.0", node_role="worker", lease_seconds=60)


def _hold(store, node):
    return store.scheduler_lease_take(node=node, host=f"host-of-{node}", version="2.7.0", lease_seconds=60)


def _open_run(store, node, number, code="APP-BACKUP-RESTORE"):
    return store.insert_job_run(JobRun(job_code=code, level="logging", status="running", message="m",
                                       host_name=f"host-of-{node}", metadata={"app_command_id": code, "pid": 9}),
                                lease=rule.LeaseToken(node=node, number=number))


# --------------------------------------------------------------------------- #
# scheduler-status
# --------------------------------------------------------------------------- #
def test_status_on_a_store_nobody_schedules_says_the_next_daemon_takes_the_lease(store, config):
    answer = scheduler_commands.status(store, config)

    assert answer["success"] and answer["operation"] == "scheduler-status"
    assert "nobody holds the scheduler lease now" in answer["message"]
    assert answer["data"]["this_node"] == "node-a" and not answer["data"]["this_node_holds"]


def test_status_on_the_holder_says_this_node_schedules(store, config):
    _node(store, "node-a")
    _hold(store, "node-a")

    answer = scheduler_commands.status(store, config)

    assert answer["data"]["this_node_holds"]
    assert answer["message"].startswith("this node schedules: lease 1, 60 s left")
    assert "no other node is standing by" in answer["message"]
    assert answer["data"]["settings"] == {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800}


def test_status_on_a_standby_names_the_node_that_schedules(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-b")

    answer = scheduler_commands.status(store, config)

    assert not answer["data"]["this_node_holds"]
    assert "node node-b on host-of-node-b schedules" in answer["message"]
    assert "this node (node-a) stands by" in answer["message"] and "1 node(s) standing by" in answer["message"]


def test_status_of_a_node_that_states_no_lease_says_its_daemon_starts_nothing(store, config):
    config.store.scheduler_lease = None

    answer = scheduler_commands.status(store, config)

    assert answer["success"], "the check ran: what it found is the answer"
    assert "states no scheduler_lease block" in answer["message"] and "upgrade-config" in answer["message"]


def test_status_gives_a_tool_root_no_identity_it_did_not_have(store, config):
    (config.runtime_dir / "node_identity").unlink()

    answer = scheduler_commands.status(store, config)

    assert answer["data"]["this_node"] == ""
    assert not (config.runtime_dir / "node_identity").exists(), "a status command reads; it makes no node"


def test_the_terminal_lines_say_each_node_and_the_runs_of_one_that_stopped_reporting(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-b")
    _open_run(store, "node-b", 1)
    _at(store, "2026-12-22T03:05:00Z")
    _node(store, "node-a")                       # node-a reports; node-b has been silent for five minutes
    _hold(store, "node-a")

    lines = scheduler_commands.lines(scheduler_commands.report(store, config))

    assert lines[0].startswith("scheduler: this node schedules: lease 2")
    assert any("node node-b" in line and "NOT REPORTING" in line and "open runs=1" in line for line in lines)
    assert "1 run(s) open on a node that is not reporting" in lines[-1] and "scheduler-node-gone" in lines[-1]


def _node_status_text(scheduler) -> str:
    return node_status.render({"node_role": "worker", "generated_at": "2026-12-22T03:00:00Z", "store": {},
                               "sqlite_path": "-", "apps": [], "scheduler": scheduler}, as_json=False)


def test_node_status_prints_the_scheduler_so_a_standby_does_not_look_idle_for_no_reason(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-b")

    text = _node_status_text(scheduler_commands.report(store, config))

    assert "scheduler: node node-b on host-of-node-b schedules: lease 1" in text
    assert "this node (node-a) stands by" in text


def test_node_status_says_the_scheduler_could_not_be_read_rather_than_fail():
    """A status report reports: a store from before the lease's tables must not cost the whole report."""
    text = _node_status_text({"error": "OperationalError: no such table: scheduler_lease"})

    assert "scheduler: not read - OperationalError: no such table: scheduler_lease" in text


# --------------------------------------------------------------------------- #
# scheduler-handover
# --------------------------------------------------------------------------- #
def test_the_holder_gives_the_lease_away_to_the_one_other_node_that_reports(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-a")

    answer = scheduler_commands.handover(store, config, {"away": True, "asked_by": "deploy-code"})

    assert answer["success"] and answer["data"]["to_node"] == "node-b" and answer["data"]["from_node"] == "node-a"
    assert "Until then nothing changes" in answer["message"]
    assert _hold(store, "node-a")["held"], "the holder schedules on until node-b takes it"
    assert _hold(store, "node-b")["handed_over"]


def test_a_standby_asks_for_the_lease_itself(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-b")

    answer = scheduler_commands.handover(store, config, {"to": "this"})

    assert answer["success"] and answer["data"]["to_node"] == "node-a"


def test_giving_away_is_refused_when_this_node_does_not_hold_the_lease(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-b")

    answer = scheduler_commands.handover(store, config, {"away": True})

    assert not answer["success"] and answer["error_kind"] == "refused"
    assert "there is nothing to give away" in answer["error"]


def test_giving_away_with_no_other_node_or_with_two_is_refused_naming_the_way_out(store, config):
    _node(store, "node-a")
    _hold(store, "node-a")

    alone = scheduler_commands.handover(store, config, {"away": True})
    assert not alone["success"] and "no other node is reporting" in alone["error"]

    _node(store, "node-b")
    _node(store, "node-c")
    three = scheduler_commands.handover(store, config, {"away": True})
    assert not three["success"] and "2 other nodes are reporting (node-b, node-c)" in three["error"]
    assert "to_node" in three["error"]

    named = scheduler_commands.handover(store, config, {"to_node": "node-c"})
    assert named["success"] and named["data"]["to_node"] == "node-c"


def test_an_ask_is_withdrawn_and_withdrawing_nothing_says_so(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-a")
    scheduler_commands.handover(store, config, {"away": True})

    first = scheduler_commands.handover(store, config, {"cancel": True})
    second = scheduler_commands.handover(store, config, {"cancel": True})

    assert first["data"] == {"cancelled": True} and second["data"] == {"cancelled": False}
    assert not _hold(store, "node-b")["held"]


def test_a_request_that_names_nobody_is_refused_with_the_forms_it_takes(store, config):
    _node(store, "node-a")
    _hold(store, "node-a")

    answer = scheduler_commands.handover(store, config, {})

    assert not answer["success"] and '{"away": true}' in answer["error"]


def test_a_hand_over_on_a_node_that_states_no_lease_is_refused(store, config):
    config.store.scheduler_lease = None

    answer = scheduler_commands.handover(store, config, {"away": True})

    assert not answer["success"] and "scheduler_lease" in answer["error"]


# --------------------------------------------------------------------------- #
# scheduler-node-gone
# --------------------------------------------------------------------------- #
def _a_node_that_went_silent_with_a_run_open(store):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-b")
    log_id = _open_run(store, "node-b", 1)
    _at(store, "2026-12-22T03:10:00Z")
    _node(store, "node-a")
    _hold(store, "node-a")
    return log_id


def test_without_confirm_it_shows_what_it_would_close_and_changes_nothing(store, config):
    log_id = _a_node_that_went_silent_with_a_run_open(store)

    answer = scheduler_commands.node_gone(store, config, {"node": "node-b"})

    assert answer["success"] and answer["data"]["applied"] is False
    assert [run["run_id"] for run in answer["data"]["open_runs"]] == [log_id]
    assert "Nothing was changed" in answer["message"]
    assert len(store.fetch_running_job_runs()) == 1 and store.scheduler_node("node-b")["state"] == "running"


def test_with_a_reason_and_confirm_it_closes_the_runs_by_update_and_marks_the_node_gone(store, config):
    log_id = _a_node_that_went_silent_with_a_run_open(store)

    answer = scheduler_commands.node_gone(store, config, {"node": "node-b", "confirm": "yes", "by": "thanh",
                                                          "reason": "container removed on 2026-12-22"})

    assert answer["success"] and answer["data"]["applied"] and answer["data"]["marked_gone"]
    assert [run["run_id"] for run in answer["data"]["closed"]] == [log_id]
    with store.connect() as conn:
        rows = conn.execute("SELECT log_id, status, message FROM job_runs").fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "timeout", "ended by UPDATE: the row is still there"
    assert "container removed on 2026-12-22" in rows[0]["message"] and "thanh" in rows[0]["message"]
    assert store.scheduler_node("node-b")["state"] == "gone"


def test_a_node_that_still_reports_is_not_gone_whatever_is_confirmed(store, config):
    _node(store, "node-a")
    _node(store, "node-b")
    _hold(store, "node-b")
    _open_run(store, "node-b", 1)

    answer = scheduler_commands.node_gone(store, config, {"node": "node-b", "confirm": "yes", "reason": "impatience"})

    assert not answer["success"] and answer["error_kind"] == "refused"
    assert "it is running, not gone" in answer["error"] and "Stop its daemon first" in answer["error"]
    assert len(store.fetch_running_job_runs()) == 1


def test_confirm_without_a_reason_is_refused(store, config):
    _a_node_that_went_silent_with_a_run_open(store)

    answer = scheduler_commands.node_gone(store, config, {"node": "node-b", "confirm": "yes"})

    assert not answer["success"] and "reason is required" in answer["error"]
    assert len(store.fetch_running_job_runs()) == 1


def test_a_node_nobody_knows_is_refused_with_the_nodes_there_are(store, config):
    _node(store, "node-a")

    answer = scheduler_commands.node_gone(store, config, {"node": "node-x", "confirm": "yes", "reason": "typo"})
    unnamed = scheduler_commands.node_gone(store, config, {})

    assert not answer["success"] and "Known nodes: node-a" in answer["error"]
    assert not unnamed["success"] and "node is required" in unnamed["error"]


def _open_catalog_run(store, node):
    """An offload the node's process started and never ended, as the backup catalog records it. The
    catalog dates its rows by the wall clock, so its start is a day the wall clock has long passed."""
    return BackupCatalogStore(store.target).start_restore_run(
        started_at="2026-12-20T03:00:30Z", action="offload", restore_id="ACME_PG_WAL", source_server_id="S",
        target_server_id="R", copy_max_retry=3, phase="copying", node_host=f"host-of-{node}",
        point_in_time="2026-12-20T03:00:00Z", claim_pid=41, claim_node=node)


def test_status_counts_a_catalog_run_among_the_runs_of_its_node(store, config):
    _a_node_that_went_silent_with_a_run_open(store)
    run_id = _open_catalog_run(store, "node-b")

    rep = scheduler_commands.status(store, config)["data"]

    [catalog_run] = [run for run in rep["open_runs"] if run["table"] == "restore_runs"]
    assert (catalog_run["run_id"], catalog_run["node"], catalog_run["host"], catalog_run["pid"]) == (
        run_id, "node-b", "host-of-node-b", 41)
    assert catalog_run["code"] == "offload ACME_PG_WAL" and catalog_run["app_command"] is False
    assert {one["node"]: one["open_runs"] for one in rep["nodes"]} == {"node-a": 0, "node-b": 2}
    assert rep["catalog_error"] == ""


def test_gone_ends_the_nodes_catalog_run_so_its_entry_is_not_held_for_good(store, config):
    log_id = _a_node_that_went_silent_with_a_run_open(store)
    run_id = _open_catalog_run(store, "node-b")
    catalog = BackupCatalogStore(store.target)

    answer = scheduler_commands.node_gone(store, config, {"node": "node-b", "confirm": "yes", "by": "thanh",
                                                          "reason": "container removed"})

    assert answer["success"] and answer["data"]["not_closed"] == []
    assert sorted((run["table"], run["run_id"]) for run in answer["data"]["closed"]) == [
        ("job_runs", log_id), ("restore_runs", run_id)]
    assert catalog.open_restore_runs() == []
    with catalog.connect() as conn:
        row = conn.execute("SELECT phase, ended_at, error_text FROM restore_runs WHERE restore_run_id = ?",
                           (run_id,)).fetchone()
    assert row["phase"] == "error" and row["ended_at"], "ended by UPDATE: the run is still in the catalog"
    assert "container removed" in row["error_text"] and "thanh" in row["error_text"]


def test_a_catalog_that_cannot_be_read_is_said_and_gone_changes_nothing(store, config, monkeypatch):
    _a_node_that_went_silent_with_a_run_open(store)
    _open_catalog_run(store, "node-b")

    def unreadable(_self):
        raise RuntimeError("restore_runs is not as this version builds it")

    monkeypatch.setattr(BackupCatalogStore, "open_restore_runs", unreadable)

    rep = scheduler_commands.status(store, config)
    answer = scheduler_commands.node_gone(store, config, {"node": "node-b", "confirm": "yes", "reason": "removed"})

    assert rep["success"], "who schedules is still answered"
    assert "restore_runs is not as this version builds it" in rep["data"]["catalog_error"]
    assert any("could not be read and are not counted" in line for line in scheduler_commands.lines(rep["data"]))
    assert not answer["success"] and answer["error_kind"] == "failed"
    assert "Nothing was changed" in answer["error"] and "restore_runs is not as this version" in answer["error"]
    assert len(store.fetch_running_job_runs()) == 1 and store.scheduler_node("node-b")["state"] == "running"


def test_a_run_gone_could_not_end_is_named_and_the_command_repeated_ends_it(store, config, monkeypatch):
    _a_node_that_went_silent_with_a_run_open(store)
    run_id = _open_catalog_run(store, "node-b")
    request = {"node": "node-b", "confirm": "yes", "reason": "removed"}

    def refused(_self, _run_id, *, error_text):
        raise RuntimeError("an end before the run's start")

    with monkeypatch.context() as patched:
        patched.setattr(BackupCatalogStore, "close_ended_restore_run", refused)
        first = scheduler_commands.node_gone(store, config, request)
    again = scheduler_commands.node_gone(store, config, request)

    assert not first["success"] and first["error_kind"] == "failed"
    assert [(run["table"], run["run_id"]) for run in first["data"]["not_closed"]] == [("restore_runs", run_id)]
    assert "an end before the run's start" in first["error"] and "repeat the command" in first["error"]
    assert len(first["data"]["closed"]) == 1, "the run that could be closed was closed"
    assert again["success"] and [(run["table"], run["run_id"]) for run in again["data"]["closed"]] == [
        ("restore_runs", run_id)]
    assert BackupCatalogStore(store.target).open_restore_runs() == []


def test_a_node_gone_that_starts_its_daemon_again_is_a_running_node_again(store, config):
    """The word was given for a machine that came back: its daemon reports, and it is a node like any other."""
    _a_node_that_went_silent_with_a_run_open(store)
    scheduler_commands.node_gone(store, config, {"node": "node-b", "confirm": "yes", "reason": "rebuilt"})

    _node(store, "node-b")

    assert store.scheduler_node("node-b")["state"] == "running"


# --------------------------------------------------------------------------- #
# Through the command line
# --------------------------------------------------------------------------- #
def test_the_three_commands_are_db_cli_commands_that_take_a_json_object():
    assert {"scheduler-status", "scheduler-handover", "scheduler-node-gone"} <= set(cli._JSON_COMMANDS)


@pytest.mark.parametrize("command", ["scheduler-status", "scheduler-handover", "scheduler-node-gone"])
def test_each_says_how_it_is_used(command, capsys):
    cli.main([command, "--help"])

    assert f"dbabrain.db.cli {command}" in "".join(capsys.readouterr())


def test_a_command_run_against_a_sqlite_store_answers_the_envelope(tmp_path, capsys, monkeypatch):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "runtime").mkdir()
    (root / "data" / "store_config.json").write_text(json.dumps({
        "backend": "sqlite", "sqlite": {"path": str(root / "runtime" / "dbabrain.sqlite")},
        "scheduler_lease": {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800,
                            "service_leave_seconds": 120}}),
        encoding="utf-8")
    config_file = root / "config.json"
    # The store is named outright: this test must never fall back to the tool root's own declaration.
    config_file.write_text(json.dumps({"store_config_file": str(root / "data" / "store_config.json"),
                                       "runtime_dir": str(root / "runtime"), "log_dir": str(root / "logs")}),
                           encoding="utf-8")
    monkeypatch.chdir(root)

    code = cli.main(["scheduler-status", "{}", "--config", str(config_file)])

    text = capsys.readouterr().out
    answer = json.loads(text[text.find("{"):])
    assert code == 0 and answer["success"] and answer["operation"] == "scheduler-status"
    assert answer["data"]["lease"]["holder_node"] == "" and answer["data"]["settings"]["lease_seconds"] == 60
    assert (root / "runtime" / "dbabrain.sqlite").is_file(), "it read the store this test declared"
