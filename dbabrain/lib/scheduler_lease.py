"""One scheduler at a time: the rules of the lease two nodes share.

Until 2.7 the node that ran the daemon was the scheduler, and a second daemon on the same store
started everything a second time - the claim indexes are per host, so nothing in the store refused it.
Every deploy therefore stopped the one scheduler there was (2.5 to 13 minutes, runs cut, rows left
open). The rule: *one node down and the other goes on; upgrade one node while the other works*.

So one row in the store, ``scheduler_lease``, says which node schedules. This module is the part of
that with no store and no process in it - what the settings are, what a node may believe about its own
lease, what a child is handed - so it can be read and tested without either.

**Three clocks, and which one decides what.**

* *The store's clock* decides who holds the lease: ``expires_at`` is written and compared there, by
  both nodes, so two nodes whose own clocks disagree still agree about the lease. The worker's clock
  is set back about a minute every day; a lease judged by a node's clock would end early or late by
  that minute.
* *A node's monotonic clock* decides what that node may still believe: :class:`OwnView`. A holder
  that cannot reach the store, or was paused, must stop starting runs **before** the store lets the
  other node take the lease - so it counts from the moment it *sent* its last accepted renewal, and
  stops ``renew_seconds`` before the lease it was granted would end. A monotonic clock does not step.
* *A node's wall clock* decides nothing here.

**What the believing does not close, the number does.** A node can believe wrongly for longer than any
margin: the store's clock set forward, a pause between its check and its start. So every run a
scheduler starts is written into the store *only if the lease still names it* - one statement - and
read back after the commit (``db.scheduler_lease``). The lease's number goes up each time the holder
changes and never comes down, and the daemon hands it to every child (:data:`ENV_VAR`), so a pass
left over from an earlier holder can finish the unit it is on and claim no other.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from dbabrain.lib import errors

#: The block of ``data/store_config.json`` that states the lease - beside the store it lives in,
#: because both nodes read the same store and must read the same lease.
CONFIG_BLOCK = "scheduler_lease"
LEASE_FIELD = "lease_seconds"
RENEW_FIELD = "renew_seconds"
HANDOVER_WAIT_FIELD = "handover_wait_seconds"
SERVICE_LEAVE_FIELD = "service_leave_seconds"
FIELDS = (LEASE_FIELD, RENEW_FIELD, HANDOVER_WAIT_FIELD, SERVICE_LEAVE_FIELD)
#: The one a block may leave out: how often the jobs a silent node holds are told of again.
HELD_AGAIN_FIELD = "held_runs_again_seconds"

#: The ``upgrade-config`` step that writes the block and the two fields of every app command.
UPGRADE_STEP = "scheduler-lease"
#: The one that writes ``service_leave_seconds`` into a block from before 2.9 (``lib.earlier_defaults``).
SERVICE_LEAVE_STEP = "service-leave"
#: The one that writes ``held_runs_again_seconds`` into a block from before 2.10.
HELD_RUNS_STEP = "held-runs"

#: The two fields of an app command that say where it runs on an estate of two nodes.
ON_STANDBY_FIELD = "on_standby"
BESIDE_FIELD = "beside_another_node"

#: How the daemon hands the lease it started a child under to that child: ``<number>:<node>``.
ENV_VAR = "DBABRAIN_SCHEDULER_LEASE"

#: How many renewals a lease must be long: a holder that misses two in a row must still learn it from
#: its own clock before the store lets the lease go.
RENEWALS_PER_LEASE = 3

#: A lease row nobody holds: what the first take finds.
NEVER = "1970-01-01T00:00:00Z"

NODE_RUNNING, NODE_STOPPED, NODE_GONE = "running", "stopped", "gone"


class LeaseNotConfigured(errors.NotConfigured):
    """The node states no lease: the daemon schedules nothing until it does."""


class LeaseConfigInvalid(errors.InvalidConfig):
    """The lease block states a field that is missing or cannot be a lease."""


@dataclass(frozen=True)
class LeaseSettings:
    """The numbers of the lease, each stated by the node - none has a value in the code."""

    #: How long a granted lease lasts on the store's clock.
    lease_seconds: int
    #: How often every daemon reports to the store: the holder renews, the standby asks.
    renew_seconds: int
    #: How long a node that no longer holds the lease lets its runs in flight finish before it cuts them.
    handover_wait_seconds: int
    #: How long a service of the lease holder - a run with no timeout, the link to dbabrain.dev - may go on answering what it
    #: has in hand once it is asked to stop; past it the daemon ends it. It takes nothing new meanwhile. ``None``: the file is
    #: from before the field - every command that opens the store reads it, and :func:`require` refuses it to a daemon.
    service_leave_seconds: int | None
    #: How long after the alert that names the jobs a silent node holds it is told again, while they are held. ``None``: told once.
    held_runs_again_seconds: int | None = None

    @property
    def own_view_seconds(self) -> int:
        """How long after *sending* an accepted renewal a holder may still start runs."""
        return self.lease_seconds - self.renew_seconds


def _not_stated(name: str, source: str) -> LeaseConfigInvalid:
    return LeaseConfigInvalid(
        f"{source}: {CONFIG_BLOCK}.{name} is not stated. The block states {', '.join(FIELDS)} - "
        f"`upgrade-config` writes it (step {SERVICE_LEAVE_STEP if name == SERVICE_LEAVE_FIELD else UPGRADE_STEP}).")


def _whole_seconds(block: Mapping[str, Any], name: str, *, source: str, least: int) -> int:
    if name not in block:
        raise _not_stated(name, source)
    value = block[name]
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise LeaseConfigInvalid(
            f"{source}: {CONFIG_BLOCK}.{name} must be a whole number of seconds, {least} or more; got {value!r}.")
    return value


def parse_settings(block: Any, *, source: str) -> LeaseSettings:
    """The ``scheduler_lease`` block as settings; a field left out or unusable is refused by name.

    But ``service_leave_seconds`` left out: this is read by every command that opens the store, those a new version runs
    before ``upgrade-config`` has written the field among them. It is the daemon's alone to have (:func:`require`)."""
    if not isinstance(block, Mapping):
        raise LeaseConfigInvalid(f"{source}: {CONFIG_BLOCK} must be an object stating {', '.join(FIELDS)}; "
                                 f"got {type(block).__name__}.")
    # A key that starts with "_" is the node's own comment, as everywhere in its files; anything else that is
    # not a field is a field somebody meant and misspelled.
    known = (*FIELDS, HELD_AGAIN_FIELD)
    unknown = sorted(str(name) for name in block if name not in known and not str(name).startswith("_"))
    if unknown:
        raise LeaseConfigInvalid(f"{source}: {CONFIG_BLOCK} states {', '.join(unknown)}, which is no field of it "
                                 f"({', '.join(known)}).")
    settings = LeaseSettings(
        lease_seconds=_whole_seconds(block, LEASE_FIELD, source=source, least=1),
        renew_seconds=_whole_seconds(block, RENEW_FIELD, source=source, least=1),
        handover_wait_seconds=_whole_seconds(block, HANDOVER_WAIT_FIELD, source=source, least=0),
        service_leave_seconds=(_whole_seconds(block, SERVICE_LEAVE_FIELD, source=source, least=0)
                               if SERVICE_LEAVE_FIELD in block else None),
        held_runs_again_seconds=(_whole_seconds(block, HELD_AGAIN_FIELD, source=source, least=60)
                                 if HELD_AGAIN_FIELD in block else None))
    if settings.lease_seconds < RENEWALS_PER_LEASE * settings.renew_seconds:
        raise LeaseConfigInvalid(
            f"{source}: {CONFIG_BLOCK}.{LEASE_FIELD} ({settings.lease_seconds}) must be at least "
            f"{RENEWALS_PER_LEASE} times {RENEW_FIELD} ({settings.renew_seconds}): a holder that misses two "
            "renewals must still stop by its own clock before the store lets the lease go.")
    return settings


def require(settings: LeaseSettings | None, *, source: str) -> LeaseSettings:
    """The settings, each stated, or the refusal a daemon gives when its node states no block or leaves one out."""
    if settings is None:
        raise LeaseNotConfigured(
            f"{source} states no {CONFIG_BLOCK} block ({', '.join(FIELDS)}): which node schedules is decided by "
            "a lease in the store since 2.7, and a daemon that cannot take one starts nothing. "
            f"`dbabrain common upgrade-config '{{\"dry_run\": false}}'` (step {UPGRADE_STEP}) writes the block.")
    if settings.service_leave_seconds is None:
        raise _not_stated(SERVICE_LEAVE_FIELD, source)
    return settings


# --------------------------------------------------------------------------- #
# What a child is handed
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class LeaseToken:
    """The lease a run was started under: the node that held it and the number it had."""

    node: str
    number: int

    def as_env(self) -> str:
        return f"{int(self.number)}:{self.node}"


def parse_token(text: Any) -> LeaseToken | None:
    """``<number>:<node>`` as a token; ``None`` for anything else - a process handed no lease has none."""
    number, _, node = str(text or "").strip().partition(":")
    if not node.strip() or not number.strip().isdigit():
        return None
    return LeaseToken(node=node.strip(), number=int(number))


def token_from_env(environ: Mapping[str, str] | None = None) -> LeaseToken | None:
    """The lease this process was started under by its daemon, or ``None`` when a person started it."""
    return parse_token((os.environ if environ is None else environ).get(ENV_VAR, ""))


# --------------------------------------------------------------------------- #
# The store's moments
# --------------------------------------------------------------------------- #
def parse_moment(value: Any) -> datetime | None:
    """A moment as either backend answers it (``...Z``, with or without a fraction), in UTC."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def moment_text(moment: datetime) -> str:
    """A moment as the store compares it: UTC, whole seconds, cut down - never rounded up, so a
    lease is never written a part of a second longer than it was granted."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def expiry(store_now: Any, lease_seconds: int) -> str:
    """When a lease granted at ``store_now`` (the store's clock) ends."""
    moment = parse_moment(store_now)
    if moment is None:
        raise errors.OperationFailed(f"the store answered no clock reading ({store_now!r}): no lease can be dated.")
    return moment_text(moment + timedelta(seconds=int(lease_seconds)))


def seconds_between(earlier: Any, later: Any) -> float | None:
    """``later - earlier`` in seconds, both the store's; ``None`` when either is not a moment."""
    first, second = parse_moment(earlier), parse_moment(later)
    if first is None or second is None:
        return None
    return (second - first).total_seconds()


def node_is_live(node: Mapping[str, Any] | None, *, store_now: Any, lease_seconds: int) -> bool:
    """Is this node's daemon reporting? ``running`` and seen within one lease, on the store's clock.

    A node that stopped cleanly, was declared gone, or has been silent for a lease is not: its runs
    still open stay open, and they do not hold the other node's schedule."""
    if not node or str(node.get("state") or "") != NODE_RUNNING:
        return False
    silent = seconds_between(node.get("seen_at"), store_now)
    return silent is not None and silent <= lease_seconds


# --------------------------------------------------------------------------- #
# What a node may believe
# --------------------------------------------------------------------------- #
class OwnView:
    """A node's own reading of whether it still holds the lease, by a clock that does not step.

    ``granted(sent)`` is called with the monotonic reading taken **before** the renewal was sent: the
    store dated the lease no earlier than that, so ``sent + lease - renew`` is before the lease ends
    on the store's clock however long the round trip took.
    """

    def __init__(self, settings: LeaseSettings) -> None:
        self._settings = settings
        self._until: float | None = None

    def granted(self, sent_monotonic: float) -> None:
        self._until = float(sent_monotonic) + self._settings.own_view_seconds

    def lost(self) -> None:
        self._until = None

    def holds(self, now_monotonic: float) -> bool:
        return self._until is not None and float(now_monotonic) < self._until

    def seconds_left(self, now_monotonic: float) -> float:
        return 0.0 if self._until is None else max(0.0, self._until - float(now_monotonic))


# --------------------------------------------------------------------------- #
# What a node is given: written into its files, read from nowhere else
# --------------------------------------------------------------------------- #
#: The lease `init` writes into a new node's ``store_config.json`` and ``upgrade-config`` into one that
#: states none: 60 s on the store's clock, reported every 10 s, 30 minutes for a node that lost the lease
#: to let its runs finish, and 2 for its services to answer what they hold - as long as dbabrain.dev waits for an
#: answer, so no call is cut by a move. In the node's file they are the node's to change; nothing that *reads* a
#: lease looks here - a node that states none is refused, not given these.
#: The jobs a silent node holds are told of again every quarter of an hour.
SHIPPED_SETTINGS = {LEASE_FIELD: 60, RENEW_FIELD: 10, HANDOVER_WAIT_FIELD: 1800, SERVICE_LEAVE_FIELD: 120, HELD_AGAIN_FIELD: 900}

#: Where each shipped app command runs on an estate of two nodes is **stated in the shipped
#: ``app_commands.json``** (``jobs/catalogue``) and read from there by :func:`shipped_placement` - no table
#: of it is kept in the code. Why each is where it is, is docs/03 (*Two nodes, one scheduler*): each node
#: serves its own console; a SQL-task or backup pass claims each unit of its work in the store under the
#: lease's number, so the new holder's pass may start while the old holder's last pass finishes; a metric
#: batch and a report are claimed by a file on their node, so the holder waits for the other node's run;
#: one poller of the bot, one answer to a question. The link to dbabrain.dev is a node's own record (docs/16): it may start
#: beside the old one, which then leaves.
def shipped_placement(shipped: Any) -> dict[str, tuple[bool, bool]]:
    """``(on_standby, beside_another_node)`` of each record of the shipped ``app_commands.json`` that
    states both as ``true`` or ``false`` - by ``app_command_id``."""
    records = shipped.get("app_commands") if isinstance(shipped, dict) else shipped
    found: dict[str, tuple[bool, bool]] = {}
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict):
            continue
        on_standby, beside = record.get(ON_STANDBY_FIELD), record.get(BESIDE_FIELD)
        if isinstance(on_standby, bool) and isinstance(beside, bool):
            found[str(record.get("app_command_id") or "")] = (on_standby, beside)
    return found


#: A command the node made itself: the lease holder alone runs it and waits for another node's run of it -
#: the placement that cannot start anything twice. Written into the record, where the node may change it.
OWN_COMMAND_PLACEMENT = (False, False)


def state_lease(document: Any, _shipped: Any = None) -> list[dict[str, str]]:
    """Write the ``scheduler_lease`` block into a ``store_config.json`` that states none (``upgrade-config``
    step ``scheduler-lease``). A node that states its own keeps it - whole: a block half stated is the
    reader's to refuse, never this step's to complete."""
    if not isinstance(document, dict) or CONFIG_BLOCK in document:
        return []
    document[CONFIG_BLOCK] = dict(SHIPPED_SETTINGS)
    return [{"where": "store_config.json", "field": CONFIG_BLOCK,
             "value": ", ".join(f"{name} {value}" for name, value in SHIPPED_SETTINGS.items())
                      + " - which node schedules is a lease in the store since 2.7; on one node it takes the "
                        "lease and schedules as before"}]


def state_held_runs_again(document: Any, _shipped: Any = None) -> list[dict[str, str]]:
    """Write ``held_runs_again_seconds`` into a block that leaves it out, at the shipped value (``upgrade-config`` step
    ``held-runs``): the alert was told once, and one missed message left six jobs standing for half an hour."""
    block = document.get(CONFIG_BLOCK) if isinstance(document, dict) else None
    if not isinstance(block, dict) or HELD_AGAIN_FIELD in block:
        return []
    block[HELD_AGAIN_FIELD] = SHIPPED_SETTINGS[HELD_AGAIN_FIELD]
    return [{"where": CONFIG_BLOCK, "field": HELD_AGAIN_FIELD,
             "value": f"{SHIPPED_SETTINGS[HELD_AGAIN_FIELD]} - the jobs a silent node holds are named on Telegram again after so long, "
                      "while they are held; leave the field out and they are named once"}]


def state_placement(document: Any, shipped: Any = None) -> list[dict[str, str]]:
    """Write ``on_standby`` and ``beside_another_node`` into every app command that states neither value.

    ``shipped`` is the shipped ``app_commands.json``: a command it holds is given the placement stated
    there; a command the node made, the placement that starts nothing twice, said in the change so its
    owner can decide otherwise. A field a record already states is kept, whatever it states."""
    records = document.get("app_commands") if isinstance(document, dict) else document
    if not isinstance(records, list):
        return []
    as_shipped = shipped_placement(shipped)
    changes: list[dict[str, str]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        command_id = str(record.get("app_command_id") or "")
        placement = as_shipped.get(command_id)
        stated = False
        for name, value in zip((ON_STANDBY_FIELD, BESIDE_FIELD), placement or OWN_COMMAND_PLACEMENT):
            if name in record:
                continue
            record[name] = value
            stated = True
            changes.append({"where": f"app_commands[{command_id}]", "field": name,
                            "value": str(value).lower() + ("" if placement else
                                                           " - not a shipped command: the placement that starts "
                                                           "nothing twice; change it if every node should run it")})
        if stated:
            _in_shipped_order(record)
    return changes


def _in_shipped_order(record: dict[str, Any]) -> None:
    """Put the two placement fields where the shipped files write them - after ``max_parallel`` - so a
    node's file reads like the one it came from. A record without ``max_parallel`` keeps them at its end."""
    if "max_parallel" not in record:
        return
    placement = {name: record[name] for name in (ON_STANDBY_FIELD, BESIDE_FIELD) if name in record}
    ordered: dict[str, Any] = {}
    for name, value in record.items():
        if name in placement:
            continue
        ordered[name] = value
        if name == "max_parallel":
            ordered.update(placement)
    record.clear()
    record.update(ordered)


__all__ = [
    "BESIDE_FIELD", "CONFIG_BLOCK", "ENV_VAR", "FIELDS", "HANDOVER_WAIT_FIELD", "LEASE_FIELD", "LeaseConfigInvalid",
    "LeaseNotConfigured", "LeaseSettings", "LeaseToken", "NEVER", "NODE_GONE", "NODE_RUNNING", "NODE_STOPPED",
    "ON_STANDBY_FIELD", "OWN_COMMAND_PLACEMENT", "OwnView", "RENEWALS_PER_LEASE", "RENEW_FIELD", "SERVICE_LEAVE_FIELD",
    "SERVICE_LEAVE_STEP", "SHIPPED_SETTINGS", "UPGRADE_STEP", "expiry", "moment_text", "node_is_live", "parse_moment", "parse_settings",
    "parse_token", "require", "seconds_between", "shipped_placement", "state_lease", "state_placement",
    "token_from_env",
]
