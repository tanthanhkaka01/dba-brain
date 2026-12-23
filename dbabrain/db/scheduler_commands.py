"""What a person, a deploy and a status page ask of the scheduler lease (2.7.0.20).

Three questions, each a ``db.cli`` command that takes a JSON object and answers the one envelope:

* ``scheduler-status`` - which node schedules, which stand by, whose runs are open. Read only.
* ``scheduler-handover`` - ask that another node take the lease, without a stop: the holder goes on until
  the node asked takes it, in one statement of its own. Or withdraw the ask.
* ``scheduler-node-gone`` - the operator's word that a node will not come back: its open runs are closed
  and it is marked gone. The one way a run of another node is ever closed, so it shows what it would close
  first and takes ``confirm`` and a ``reason``.

They are here and not in ``db/cli.py`` so they can be called with a store and no process: the status
report (``db.node_status``) and the tests read the same functions the commands run.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from dbabrain.lib import errors, node_identity, response
from dbabrain.lib import scheduler_lease as rule

STATUS_USAGE = (
    "Usage: python -m dbabrain.db.cli scheduler-status '<json>' [--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Which node holds the scheduler lease, which nodes stand by, and whose runs are open. Reads; writes\n"
    "nothing but the lease's first row on a store that has none.\n"
    "\n"
    "  {}\n"
    "\n"
    "data: {this_node, this_node_holds, settings, services: [{code, open_here}], store_now, lease: {number, holder_node, holder_host,\n"
    "       holder_version, expires_at, seconds_left, held, previous_node}, handover, nodes: [{node, host,\n"
    "       version, state, live, holds_lease, seen_at, silent_seconds, open_runs}], open_runs: [...],\n"
    "       catalog_error}\n"
    "\n"
    "open_runs: the app commands and units of job_runs, the SQL task runs of sql_runs and the backup\n"
    "catalog's restore / copy / offload runs (restore_runs). catalog_error says why the catalog's are not\n"
    "among them when they could not be read; it is empty when they are.\n"
)

HANDOVER_USAGE = (
    "Usage: python -m dbabrain.db.cli scheduler-handover '<json>' [--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Ask that another node take the scheduler lease. Nothing stops: the holder schedules until the node\n"
    "asked takes the lease, at its next report (renew_seconds); from then the old holder starts nothing,\n"
    "stops its services, and lets its runs in flight finish for handover_wait_seconds. An ask the node\n"
    "does not take within one lease lapses and changes nothing.\n"
    "\n"
    '  {"to": "this"}                 this node takes the lease (run it on the node that should schedule)\n'
    '  {"away": true}                 this node gives the lease to the one other node that is reporting\n'
    '  {"to_node": "<identity>"}      that node takes the lease\n'
    '  {"cancel": true}               withdraw an ask not yet taken\n'
    "\n"
    "Fields:\n"
    "  asked_by   who is asking; kept on the lease row until the lease moves\n"
    "\n"
    "Refused, saying why: the node asked holds the lease already, is not reporting, or another ask stands.\n"
)

NODE_GONE_USAGE = (
    "Usage: python -m dbabrain.db.cli scheduler-node-gone '<json>' [--config ...] [--key ... | --key-base64 ...]\n"
    "\n"
    "Say that a node is gone: every run it left open is closed (by UPDATE - nothing is deleted) and the\n"
    "node is marked gone, so the node that schedules starts those entries again. dbabrain never closes\n"
    "another node's run by itself: no age and no lost lease proves that a backup on a machine it cannot\n"
    "see has stopped. This command is that proof, given by a person - make sure the machine is down, or\n"
    "its dbabrain is, before giving it.\n"
    "\n"
    '  {"node": "<identity>"}                                           what would be closed; changes nothing\n'
    '  {"node": "<identity>", "reason": "...", "confirm": "yes"}         close and mark\n'
    "\n"
    "Fields:\n"
    "  node      the node identity, as scheduler-status lists it\n"
    "  reason    why it is gone; kept on the node's row and in each closed run's message\n"
    "  by        who says so; kept beside the reason\n"
    "  confirm   \"yes\" to do it\n"
    "\n"
    "Refused while the node is still reporting to the store: a node that reports is not gone.\n"
)


def this_node(config: Any) -> str:
    """The identity of the node this tool root is, read where its daemon wrote it - ``""`` when no daemon
    has run here. Read, never made: a status command must not give a root an identity."""
    try:
        return node_identity.identity_path(Path(config.runtime_dir)).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def schedules_here(store: Any, config: Any) -> bool:
    """Does this node hold the scheduler lease right now? What the console's health path asks, every few
    seconds, for the proxy in front of two nodes (2.7.0.20) - so it is one read of the lease row and the
    store's clock, not the status a person reads (the nodes, every open run, the backup catalog).

    Judged as the store judges it: the row names this node and has not ended on the store's own clock. A
    tool root no daemon has run in has no identity and holds nothing. Whatever the store raises goes to
    the caller, which answers that it does not know."""
    here = this_node(config)
    if not here:
        return False
    return _names_and_has_not_ended(store.scheduler_lease_read(), here)


def _names_and_has_not_ended(lease: dict[str, Any], node: str) -> bool:
    left = rule.seconds_between(lease["store_now"], lease["expires_at"])
    return lease["holder_node"] == node and left is not None and left > 0


class LeaseWatch:
    """`schedules_here`, asked every few seconds by one process - on one connection that is kept.

    The proxy in front of two nodes asks each console's health path every `check_seconds`, for as long
    as the node runs. A store connection is the whole cost of that ask: on the first run of two real
    containers (2026-12-22) one new connection to PostgreSQL took 91 ms of CPU - the password proof,
    computed in Python - against a millisecond for the read; at an ask every 2 s that is a twentieth of
    a processor on each node, to say "holder" or "standby". So the reader the console is given keeps
    its connection, and what it reads is unchanged: the lease row and the store's own clock, in one
    statement, at every ask.

    * **Every statement commits where it ends.** The store's clock is its transaction's: on a
      connection left inside one, "now" would stand still and a lease would never be seen to end.
    * **A kept connection that fails is replaced once, at that ask** - the store restarted, the
      connection was cut while idle. A new connection that fails too is the store not answering: it is
      raised, and the console answers that it does not know.
    * **It waits for an answer no longer than a connection may take** (the store's own
      ``connect_timeout_seconds``). Every other connection of the store waits for ever once it is open - a
      long statement is not a failed connect; this one asks a single row, and a store that froze without
      closing anything would otherwise hold it until the process ended.
    * **One ask at a time on it, and none waits for it.** A connection is not shared between threads. An
      ask that finds another on the kept connection - milliseconds, unless the store has stopped
      answering - asks on a connection of its own, as every ask did before one was kept. Waiting in
      line instead is how an hour without the store becomes a thousand threads, each behind the last
      one's timeout.
    * A SQLite store keeps none: its connection belongs to the thread that opened it, and costs
      nothing to open.
    """

    def __init__(self, store: Any, config: Any) -> None:
        self._store, self._config = store, config
        self._kept: Any = None
        self._one_at_a_time = threading.Lock()

    def schedules_here(self) -> bool:
        here = this_node(self._config)
        if not here:
            return False
        if self._store.target.is_sqlite:
            return _names_and_has_not_ended(self._store.scheduler_lease_read(), here)
        if not self._one_at_a_time.acquire(blocking=False):
            return _names_and_has_not_ended(self._store.scheduler_lease_read(), here)
        try:
            return _names_and_has_not_ended(self._read(), here)
        finally:
            self._one_at_a_time.release()

    def _read(self) -> dict[str, Any]:
        from dbabrain.db import postgres_store
        from dbabrain.db.scheduler_lease import each_statement_commits

        if self._kept is not None:
            try:
                found = self._store.scheduler_lease_row(self._kept)
            except Exception:  # noqa: BLE001 - whatever broke the kept connection, the next step is the same.
                found = None
            if found is not None:
                return found
            self.close()
        # The first ask, or the kept connection broke. `scheduler_lease_read` is the whole of the read as
        # every other caller has it - it makes the row on a store that has none, and raises when the store
        # does not answer; only after it answered is a connection worth keeping.
        found = self._store.scheduler_lease_read()
        kept = self._store.connect()
        try:
            each_statement_commits(kept)
            postgres_store.answer_within(
                kept.raw, postgres_store.connect_timeout_seconds(self._store.target.store.postgresql))
        except Exception:
            kept.close()
            raise
        self._kept = kept
        return found

    def close(self) -> None:
        kept, self._kept = self._kept, None
        if kept is not None:
            try:
                kept.close()
            except Exception:  # noqa: BLE001 - a connection that is already dead closes with an error; it is gone.
                pass


def _settings(config: Any) -> rule.LeaseSettings | None:
    return getattr(config.store, "scheduler_lease", None)


def report(store: Any, config: Any) -> dict[str, Any]:
    """The lease as this node sees it - what ``scheduler-status`` answers and ``node-status`` shows."""
    settings = _settings(config)
    status = store.scheduler_status(lease_seconds=settings.lease_seconds if settings else None)
    here = this_node(config)
    lease = status["lease"]
    services, services_error = lease_services(config, here, status.get("open_runs") or [])
    return {
        "this_node": here,
        "this_node_holds": bool(here) and lease["held"] and lease["holder_node"] == here,
        "settings": ({"lease_seconds": settings.lease_seconds, "renew_seconds": settings.renew_seconds,
                      "handover_wait_seconds": settings.handover_wait_seconds} if settings else None),
        "services": services,
        "services_error": services_error,
        **status,
    }


def lease_services(config: Any, here: str, open_runs: list[dict[str, Any]], *,
                   data_dir: Path | None = None) -> tuple[list[dict[str, Any]], str]:
    """The services of the lease holder as this node's own ``app_commands.json`` states them, and whether
    this node has a run of each open now.

    A service is a command the lease holder alone runs and the daemon never ends by a timeout
    (``timeout: 0``, ``on_standby: false``) - an estate's link to dbabrain.dev is one; the keeper stops
    exactly these at once when the lease is lost (``jobs.scheduler_lease.runs_to_stop``). The commands
    the package ships have none: its one command without a timeout, the console, runs on every node. A
    rolling deploy reads
    this on the node that took the lease: until each is open there, what the old holder served is served
    by nobody, and the old container is not the next thing to replace. Which commands they are is the
    node's configuration - no command is named here.

    A status report reads and never refuses: a file that cannot be read is said (the second value), and
    the list is empty.
    """
    from dbabrain.lib import app_schedule
    from dbabrain.lib.config import load_json_file

    if data_dir is None:
        from dbabrain.lib.paths import DEFAULT_DATA_DIR

        data_dir = DEFAULT_DATA_DIR
    path = Path(data_dir) / "app_commands.json"
    try:
        records = (load_json_file(path) if path.is_file() else {}).get("app_commands", [])
        node_role = getattr(config, "node_role", "master")
        found = []
        for item in records:
            command, _warnings = app_schedule.parse_app_command(item, log_scope=str(item.get("log_scope") or ""))
            if (command.active and command.on_standby is False and command.timeout_disabled
                    and app_schedule.runs_on_node(command, node_role)):
                found.append(command.app_command_id)
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with the file, the report still answers.
        return [], f"{type(exc).__name__}: {str(exc)[:300]}"
    open_here = {str(run.get("code")) for run in open_runs if here and run.get("node") == here}
    return [{"code": code, "open_here": code in open_here} for code in sorted(found)], ""


def say(rep: dict[str, Any]) -> str:
    """One sentence for a person: who schedules, and what this node is to that."""
    lease = rep["lease"]
    if rep.get("settings") is None:
        return ("this node states no scheduler_lease block in store_config.json: its daemon starts nothing "
                f"(upgrade-config, step {rule.UPGRADE_STEP}, writes it)")
    if not lease["held"]:
        last = f"; node {lease['holder_node']} held it last" if lease["holder_node"] else ""
        return f"nobody holds the scheduler lease now (lease {lease['number']}{last}): the next daemon to report takes it"
    whose = ("this node" if rep["this_node_holds"]
             else f"node {lease['holder_node']} on {lease['holder_host'] or 'an unknown host'}")
    standing = [one for one in rep["nodes"] if one["live"] and not one["holds_lease"]]
    text = (f"{whose} schedules: lease {lease['number']}, {int(lease['seconds_left'] or 0)} s left of it, "
            f"version {lease['holder_version'] or 'unknown'}")
    if not rep["this_node_holds"] and rep["this_node"]:
        text += f"; this node ({rep['this_node']}) stands by"
    text += (f"; {len(standing)} node(s) standing by" if standing else "; no other node is standing by")
    handover = rep.get("handover")
    if handover and handover["stands"]:
        text += f"; a hand-over to node {handover['to_node']} was asked by {handover['asked_by'] or 'someone'}"
    return text


def lines(rep: dict[str, Any]) -> list[str]:
    """The same for a terminal, a few lines: the sentence, each node, and the runs of nodes not reporting."""
    out = [f"scheduler: {say(rep)}"]
    for one in rep["nodes"]:
        mark = "holds the lease" if one["holds_lease"] else ("standing by" if one["live"] else one["state"]
                                                             if one["state"] != rule.NODE_RUNNING
                                                             else "NOT REPORTING")
        silent = one["silent_seconds"]
        out.append(f"  node {one['node']}  host={one['host']}  version={one['version']}  {mark}  "
                   f"seen {int(silent) if silent is not None else '?'} s ago  open runs={one['open_runs']}")
    live = {one["node"] for one in rep["nodes"] if one["live"]}
    left = [run for run in rep["open_runs"] if run["node"] and run["node"] not in live]
    if left:
        out.append(f"  {len(left)} run(s) open on a node that is not reporting - they stay open, and the same "
                   "entries are not started, until that node's daemon starts again or scheduler-node-gone says "
                   "it is gone")
    if rep.get("catalog_error"):
        out.append("  the backup catalog's open runs could not be read and are not counted above: "
                   f"{rep['catalog_error']}")
    return out


def status(store: Any, config: Any) -> dict[str, Any]:
    rep = report(store, config)
    return response.ok("scheduler-status", message=say(rep), data=rep)


def handover(store: Any, config: Any, request: dict[str, Any]) -> dict[str, Any]:
    operation = "scheduler-handover"
    try:
        settings = rule.require(_settings(config), source="data/store_config.json")
        asked_by = str(request.get("asked_by") or "cli")
        if request.get("cancel"):
            withdrawn = store.scheduler_handover_cancel()
            return response.ok(operation, data={"cancelled": bool(withdrawn)},
                               message="the hand-over was withdrawn; the holder keeps the lease" if withdrawn
                               else "no hand-over was waiting; nothing changed")
        rep = report(store, config)
        here = rep["this_node"]
        to_node = str(request.get("to_node") or "").strip()
        if str(request.get("to") or "").strip().lower() == "this":
            if not here:
                raise errors.Refused("this tool root has no node identity: no daemon has run here, so it cannot "
                                     "take the lease.")
            to_node = here
        elif request.get("away"):
            if not rep["this_node_holds"]:
                raise errors.Refused(f"this node does not hold the scheduler lease ({say(rep)}): there is nothing "
                                     "to give away.")
            others = [one["node"] for one in rep["nodes"] if one["live"] and one["node"] != here]
            if len(others) != 1:
                raise errors.Refused(
                    ("no other node is reporting to the store" if not others
                     else f"{len(others)} other nodes are reporting ({', '.join(others)})")
                    + ": name the node that takes the lease with to_node, or stop this node and let its lease end.")
            to_node = others[0]
        if not to_node:
            raise errors.InvalidRequest('say who takes the lease: {"to": "this"}, {"away": true} or '
                                        '{"to_node": "<identity>"} - or {"cancel": true}.')
        answer = store.scheduler_handover_ask(to_node=to_node, asked_by=asked_by,
                                              lease_seconds=settings.lease_seconds)
    except errors.DbaBrainError as exc:
        return response.fail(operation, str(exc), kind=errors.kind_of(exc))
    return response.ok(
        operation, data={**answer, "renew_seconds": settings.renew_seconds,
                         "handover_wait_seconds": settings.handover_wait_seconds},
        message=(f"node {to_node} was asked to take the scheduler lease from node {answer['from_node'] or '(nobody)'}; "
                 f"it takes it at its next report, within {settings.renew_seconds} s. Until then nothing changes; "
                 f"the ask lapses at {answer['until']}."))


def node_gone(store: Any, config: Any, request: dict[str, Any]) -> dict[str, Any]:
    operation = "scheduler-node-gone"
    node = str(request.get("node") or "").strip()
    if not node:
        return response.fail(operation, "node is required: the node identity, as scheduler-status lists it.",
                             kind=errors.KIND_REQUEST)
    rep = report(store, config)
    known = {one["node"]: one for one in rep["nodes"]}
    runs = [run for run in rep["open_runs"] if run["node"] == node]
    row = known.get(node)
    plan = {"node": node, "state": row["state"] if row else None, "seen_at": row["seen_at"] if row else None,
            "open_runs": runs, "applied": False}
    if row is None and not runs:
        return response.fail(operation, f"no node {node} has reported to this store and no open run names it. "
                                        f"Known nodes: {', '.join(sorted(known)) or 'none'}.",
                             data=plan, kind=errors.KIND_REQUEST)
    if row is not None and row["live"]:
        return response.fail(
            operation, f"node {node} on {row['host']} reported to the store {int(row['silent_seconds'] or 0)} s "
                       "ago: it is running, not gone. Stop its daemon first - a run closed here while its "
                       "process still works is the run the next scan starts a second time.",
            data=plan, kind=errors.KIND_REFUSED)
    if rep.get("catalog_error"):
        # Its restore / copy / offload runs cannot be listed, so what "gone" would close is not known: a node
        # marked gone with a run still open holds that run's entry with nothing left to say so.
        return response.fail(
            operation, f"node {node}: the backup catalog's open runs could not be read - {rep['catalog_error']} "
                       "- so the runs this would close cannot be listed. Nothing was changed; repeat when the "
                       "catalog answers.", data=plan, kind=errors.KIND_FAILED)
    if str(request.get("confirm") or "").strip().lower() != "yes":
        return response.ok(operation, data=plan,
                           message=f"node {node}: {len(runs)} open run(s) would be closed and the node marked gone. "
                                   'Nothing was changed - repeat with "reason" and "confirm": "yes".')
    reason = str(request.get("reason") or "").strip()
    if not reason:
        return response.fail(operation, "reason is required with confirm: it is kept on the node's row and in "
                                        "each closed run's message.", data=plan, kind=errors.KIND_REQUEST)
    done = store.scheduler_node_gone(node=node, by=str(request.get("by") or "cli"), reason=reason)
    data = {**plan, "applied": True, "closed": done["closed"], "not_closed": done["not_closed"],
            "marked_gone": done["marked_gone"]}
    if done["not_closed"]:
        named = "; ".join(f"{run['table']} {run['run_id']} ({run['code']}): {run['error']}"
                          for run in done["not_closed"])
        return response.fail(
            operation, f"node {node} is marked gone and {len(done['closed'])} open run(s) were closed, but "
                       f"{len(done['not_closed'])} could not be: {named}. Those stay open and hold their "
                       "entries; repeat the command to close them.", data=data, kind=errors.KIND_FAILED)
    return response.ok(operation, data=data,
                       message=f"node {node} is marked gone; {len(done['closed'])} open run(s) closed. "
                               "The node that holds the scheduler lease starts those entries by their schedule.")


__all__ = ["HANDOVER_USAGE", "LeaseWatch", "NODE_GONE_USAGE", "STATUS_USAGE", "handover", "lease_services", "lines",
           "node_gone", "report", "say", "schedules_here", "status", "this_node"]
