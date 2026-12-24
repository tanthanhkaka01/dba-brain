"""May the process the scheduler started for a command go on with another pass of it?

The scheduler starts a process for each pass of a command it runs every second or two, and the process ends with its
pass. A collect pass on a busy estate always finds the next metrics due when it ends, so the next process - an
interpreter, the tool, its configuration, and the ``metric-batch`` processes the pass keeps - was started to do what
the one before was ready for. A process that goes on instead must stop wherever the scheduler would have started
nothing, so it asks what the scheduler asks, of the same files and the same store, before each further pass:

* is the command still there, switched on, this node's and inside its hours;
* does the scheduler lease still name the node and the number this process was started under - a lease handed to the
  other node ends it with the pass it is on, which is what the other node waits for;
* is it due again - ``repeat_interval`` after its newest start, this process's last pass or another process of it
  (``lib.app_schedule``);
* does nobody ask for a run of it: a "Run now" is started by the scheduler, in the place this process leaves.

A process a person started, or one the scheduler gave no lease, is one pass: :func:`refusal` says so.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from dbabrain.db.run_requests import RunRequestStore
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import app_schedule, scheduler_lease
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from dbabrain.lib.time_window import run_anchor
from dbabrain.lib.timezone import display_now

COMMANDS_FILE = "app_commands.json"


def refusal(config: Any, *, pass_started: datetime, data_dir: Path = DEFAULT_DATA_DIR,
            environ: Mapping[str, str] | None = None) -> str:
    """Why this process begins no other pass, or ``""``: it may. ``pass_started`` is when the pass before began."""
    command_id = app_schedule.command_id_from_env(environ)
    token = scheduler_lease.token_from_env(environ)
    if not command_id or token is None:
        return "the scheduler did not start this process under its lease"
    record = next((item for item in load_json_file(Path(data_dir) / COMMANDS_FILE).get("app_commands") or []
                   if isinstance(item, dict) and str(item.get("app_command_id")) == command_id), None)
    if record is None:
        return f"{COMMANDS_FILE} holds no {command_id}"
    command, _warnings = app_schedule.parse_app_command(record, log_scope=str(record.get("log_scope") or ""))
    if not command.active:
        return f"{command_id} is switched off"
    if not app_schedule.runs_on_node(command, getattr(config, "node_role", "master")):
        return f"{command_id} is not this node's to run"
    if not app_schedule.window_open(command, display_now()):
        return f"{command_id} is outside its allowed hours"
    store = DbaBrainStore.from_config(config)
    if not store.scheduler_lease_names(token):
        return "the scheduler lease no longer names this node under the number this process was started with"
    # The scheduler counts from the newest start of the command, and another process of it may be that one.
    newest = run_anchor(store.scheduler_latest_run_of_node(command_id, token.node))
    began = pass_started.astimezone(timezone.utc) if newest is None else max(newest, pass_started)
    verdict = app_schedule.due(command, {"status": "done", "started_at": began})
    if not verdict.due:
        return f"{command_id} is not due again yet: {verdict.reason}"
    if RunRequestStore.from_config(config).pending_for(command_id) is not None:
        return f"a run of {command_id} is asked for: the scheduler starts it"
    return ""
