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

:func:`run_passes` is the whole of it for a command that runs every second or two and mostly finds nothing: the
Telegram workflow and the assistant. A minute was 33 processes of theirs, each an interpreter and the tool,
to ask the store and Telegram a question. The process waits out the ``repeat_interval`` itself, which the collection
never has to. **Only where the scheduler runs one process of the command at a time** (``sync``): beside a waiting
process of an ``async`` command it would start the next, and the next. So the SQL tasks are not run this way, and
**backup and restore are not**: they start a process a pass, as they always did.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from dbabrain.db.run_requests import RunRequestStore
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import app_schedule, app_timeout, scheduler_lease
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from dbabrain.lib.time_window import run_anchor
from dbabrain.lib.timezone import display_now

COMMANDS_FILE = "app_commands.json"

#: A pass is begun while this much of the command's timeout is left: the scheduler counts it from the start of the
#: process, and a pass begun late must not be cut where one of a process of its own would have finished.
TIMEOUT_LEFT = 0.9


def run_passes(one_pass: Callable[[], int], *, load_config: Callable[[], Any], seconds: Callable[[Any], int | None],
               data_dir: Path = DEFAULT_DATA_DIR, environ: Mapping[str, str] | None = None,
               sleep: Callable[[float], None] = time.sleep) -> int:
    """``one_pass`` once - and again, for as long as the node states (``seconds`` of its configuration, read anew;
    ``None``: a process a pass) and the scheduler would start it. A pass that did not end well ends the process with
    its code: what follows an error is the scheduler's to decide (``retry_interval``)."""
    while True:
        started = datetime.now(timezone.utc)
        code = one_pass()
        if code or not _goes_on(load_config, seconds, started, data_dir=data_dir, environ=environ, sleep=sleep):
            return code


def _goes_on(load_config: Callable[[], Any], seconds: Callable[[Any], int | None], started: datetime, *, data_dir: Path,
             environ: Mapping[str, str] | None, sleep: Callable[[float], None]) -> bool:
    command_id = app_schedule.command_id_from_env(environ)
    if not command_id or scheduler_lease.token_from_env(environ) is None:
        return False   # a person's run, answered before anything is read
    try:
        stated = seconds(load_config())
        command = _command(command_id, data_dir)
        if not stated or command is None or command.run_mode.is_async:
            return False
        gone = time.monotonic() - app_timeout.PROCESS_STARTED
        limit = app_timeout.timeout_seconds(environ)
        until = stated if limit is None else min(stated, limit * (1 - TIMEOUT_LEFT))
        spent = (datetime.now(timezone.utc) - started).total_seconds()
        wait = max(0.0, float(command.repeat_interval_seconds or 0) - spent)
        if gone + wait >= until:
            return False
        sleep(wait)
        return not refusal(load_config(), pass_started=started, data_dir=data_dir, environ=environ)
    except Exception:  # noqa: BLE001 - see metrics.cli._goes_on: this pass is done and said; the next process meets it
        return False


def _command(command_id: str, data_dir: Path) -> app_schedule.AppCommand | None:
    """The command as the node's file has it now, or ``None``."""
    record = next((item for item in load_json_file(Path(data_dir) / COMMANDS_FILE).get("app_commands") or []
                   if isinstance(item, dict) and str(item.get("app_command_id")) == command_id), None)
    return None if record is None else app_schedule.parse_app_command(
        record, log_scope=str(record.get("log_scope") or ""))[0]


def refusal(config: Any, *, pass_started: datetime, data_dir: Path = DEFAULT_DATA_DIR,
            environ: Mapping[str, str] | None = None) -> str:
    """Why this process begins no other pass, or ``""``: it may. ``pass_started`` is when the pass before began."""
    command_id = app_schedule.command_id_from_env(environ)
    token = scheduler_lease.token_from_env(environ)
    if not command_id or token is None:
        return "the scheduler did not start this process under its lease"
    command = _command(command_id, data_dir)
    if command is None:
        return f"{COMMANDS_FILE} holds no {command_id}"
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
    verdict = app_schedule.due(command, {"status": "done", "started_at": began}, datetime.now(timezone.utc))
    if not verdict.due:
        return f"{command_id} is not due again yet: {verdict.reason}"
    if RunRequestStore.from_config(config).pending_for(command_id) is not None:
        return f"a run of {command_id} is asked for: the scheduler starts it"
    return ""
