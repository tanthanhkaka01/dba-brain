"""A change between the two newest reads of an inventory metric, as rows of its own (2.1.0; in the engine since 0.38.0).

A ``store`` collector (docs/04): the change
report of ``SECURITY_HOST_ADMINS`` (who can administer the host) and ``SECURITY_DATA_ENCRYPTION`` (whether
each database's files are encrypted) - ``SECURITY_HOST_ADMINS_CHANGE`` and
``SECURITY_DATA_ENCRYPTION_CHANGE``, one file for both. Their rows are OK on purpose: a WARNING for every
member of ``sudo`` would fire on every host, on every read, for ever. What somebody has to look at is the
moment one of them **changes**. This file was ``lib/change_alert.py`` and the engine's ``_change_results``
until 2.1.0; the rules are the same. Two more inventories use it since 2.1.0, each with its own levels:
``POSTGRES_IDENTITY_CHANGE`` (``POSTGRES_IDENTITY_ROLE``'s role, timeline and system identifier - a
promotion, a new timeline, another cluster at the address) and ``POSTGRES_SETTINGS_CHANGE`` (the settings
``SQL_CONFIGURATION`` reads off their defaults on PostgreSQL, by name).

It runs on the dbabrain node right after its source's read of the same pass, reaches no host and no
database, and reads only ``DBABRAIN_STORE_READS`` (the source's two newest good reads, each item's
``metric_value`` and ``metric_unit``) and its environment:

* ``CHANGE_ADDED_STATUS`` / ``CHANGE_REMOVED_STATUS`` / ``CHANGE_CHANGED_STATUS`` - the status a change of
  that kind is reported at (LOGGING, WARNING, ERROR or CRITICAL), or ``NONE``: not reported (the
  encryption inventory reports ``changed`` only - a database created or dropped is not a security event);
* ``FRESH_READ_SECONDS`` - how old the newest read may be and still be this pass's. Older, the source's
  read of this pass failed (a failed read is never handed over) and nothing is compared: "could not read
  the host" is the source's own failure row, never "every administrator was removed".

The rules: the **first read is the baseline** - nothing to compare, nothing reported; a read that
**failed** is never a baseline (the store never hands one over); a section of the inventory the source
could not read (``metric_unit`` ``unreadable``, its item the section) on **either** read is skipped whole;
rows of unit ``summary`` (what the read was made with) are not inventory. Items are ``<section>:<name>``. A read
may say what it is made of, in a summary row ``sections`` (``account|sudo|key``): a section only one of the two reads is made of is
**a baseline, not news** - a collector that reads more after an upgrade raised an ERROR for every account it had not looked at before.
So is a section the two reads **listed in different ways**: its name carries the number of the way, ``dynamic@2``, 1 where none is
said. A collector that gives something a row of its own, or drops, names or values one otherwise, raises the number of that section -
595 changes on 70 hosts were one collector's new way of listing. The other sections are compared as ever.

And so is an item the metric's setting ``CHANGE_LEAVE_OUT`` names (patterns, with a blank between them): a thing that comes and
goes by its nature. The DHCP client opens its port for seconds at every renewal, and was 84 changes of one host's ports - every
one of them. The item stays in the list while it is there.

Every outcome is a row. Each change is ``change:<kind>:<item>``, unit ``change``, its value the item's
value after (before, when removed), naming the two reads and the stored rows it was made from
(``source_metric``, ``source_ids``, ``source_at`` - ``|`` between values). One ``changes`` row, unit
``summary``, says what was compared, or why nothing was.
"""

from __future__ import annotations

import os
from fnmatch import fnmatchcase

from dbabrain.lib import store_reads
from dbabrain.lib.store_reads import CHANGE_UNIT, SECTIONS_ITEM, SUMMARY_UNIT, UNREADABLE_UNIT

#: Units whose rows are not inventory items.
NOT_COMPARED_UNITS = frozenset({UNREADABLE_UNIT, SUMMARY_UNIT, CHANGE_UNIT})
KINDS = ("added", "removed", "changed")


def _summary(status: str, message: str) -> dict:
    return {"metric_item": "changes", "metric_value": None, "metric_unit": SUMMARY_UNIT, "status": status,
            "message": message}


def _levels(env: dict) -> dict[str, str]:
    """``{kind: STATUS}`` for the kinds reported; a word that is no status is not a level, and says so."""
    levels: dict[str, str] = {}
    for kind in KINDS:
        word = str(env.get(f"CHANGE_{kind.upper()}_STATUS", "") or "").strip().upper()
        word = "WARNING" if word == "WARN" else word
        if word in store_reads.EVENT_STATUSES:
            levels[kind] = word
    return levels


def _inventory(read: dict) -> tuple[dict[str, dict], set[str]]:
    """``item -> its handed row`` of the rows that are inventory, and the sections unreadable in it."""
    items: dict[str, dict] = {}
    unreadable: set[str] = set()
    for item, row in (read.get("items") or {}).items():
        unit = str(row.get("metric_unit") or "").lower()
        if unit == UNREADABLE_UNIT:
            unreadable.add(item)
        elif unit not in NOT_COMPARED_UNITS:
            items[item] = row
    return items, unreadable


def _in_section(item: str, sections: set[str]) -> bool:
    return any(item == section or item.startswith(section + ":") for section in sections)


#: The way a section was listed where its name in the row ``sections`` says no number (``dynamic@2``).
FIRST_WAY = "1"


def _made_of(read: dict) -> tuple[dict[str, str], bool]:
    """``section -> the way it was listed`` of a read, and whether it says so itself; one that does not is made of the
    sections it has a row of, listed the first way."""
    items = read.get("items") or {}
    stated = items.get(SECTIONS_ITEM) or {}
    if str(stated.get("metric_unit") or "").lower() == SUMMARY_UNIT and stated.get("metric_value"):
        named = [name.partition("@") for name in str(stated["metric_value"]).split("|") if name]
        return {section: way or FIRST_WAY for section, _, way in named}, True
    return {item.partition(":")[0]: FIRST_WAY for item in items}, False


def not_comparable(previous: dict, current: dict) -> tuple[set[str], set[str]]:
    """The sections one of the two reads is made of and the other is not, and those the two listed in different ways. Known
    only where a read says it: without that a section with no row may be one whose last item went, which is news."""
    before, said_before = _made_of(previous)
    after, said_after = _made_of(current)
    if not (said_before or said_after):
        return set(), set()
    return set(before) ^ set(after), {name for name in set(before) & set(after) if before[name] != after[name]}


def changes(previous: dict, current: dict, leave_out: tuple[str, ...] = ()) -> list[dict]:
    """What differs between two reads: ``[{kind, item, before, after, before_id, after_id}]``, by item. ``leave_out``: patterns of
    items whose coming and going is no news."""
    before, skipped_before = _inventory(previous)
    after, skipped_after = _inventory(current)
    skipped = (skipped_before | skipped_after).union(*not_comparable(previous, current))
    found: list[dict] = []
    for item in sorted(set(before) | set(after)):
        if _in_section(item, skipped) or any(fnmatchcase(item, pattern) for pattern in leave_out):
            continue
        old, new = before.get(item), after.get(item)
        old_value = "" if old is None else str(old.get("metric_value") or "")
        new_value = "" if new is None else str(new.get("metric_value") or "")
        if old is None:
            kind = "added"
        elif new is None:
            kind = "removed"
        elif old_value != new_value:
            kind = "changed"
        else:
            continue
        found.append({"kind": kind, "item": item, "before": old_value, "after": new_value,
                      "before_id": "" if old is None else str(old.get("result_id")),
                      "after_id": "" if new is None else str(new.get("result_id"))})
    return found


def change_message(change: dict, *, previous_at: str, current_at: str) -> str:
    """One line saying what changed and between which two reads."""
    kind, item = change["kind"], change["item"]
    if kind == "added":
        what = f"added: {item} ({change['after']})" if change["after"] else f"added: {item}"
    elif kind == "removed":
        what = f"removed: {item} (was {change['before']})" if change["before"] else f"removed: {item}"
    else:
        what = f"changed: {item}: {change['before'] or '-'} -> {change['after'] or '-'}"
    return f"{what} | between the read of {previous_at} and the read of {current_at}"


def evaluate(handover: dict, env: dict | None = None, *, now: float | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds every case without a process."""
    env = os.environ if env is None else env
    source = str(handover.get("metric_code") or "the source")
    state = str(handover.get("state") or "")
    if state == "store_error":
        return [_summary("UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                    f"nothing compared, source_metric={source}")]
    reads = list(handover.get("reads") or [])
    if not reads:
        return [_summary("OK", f"no read of {source} in the store yet - nothing to compare")]
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    moment = store_reads.epoch(handover.get("as_of")) if now is None else now
    newest_at = str(reads[0].get("collected_at") or "")
    newest = store_reads.epoch(newest_at)
    if moment is not None and newest is not None and moment - newest > fresh:
        return [_summary("OK", f"the newest good read of {source} is from {newest_at}, {moment - newest:.0f}s ago: "
                               "it was not read in this pass (the read failed or did not run) - nothing compared")]
    if len(reads) < 2:
        return [_summary("OK", f"first read of {source} ({newest_at}) - the baseline, nothing to compare")]
    previous_at = str(reads[1].get("collected_at") or "")
    levels = _levels(env)
    rows: list[dict] = []
    leave_out = tuple(str(env.get("CHANGE_LEAVE_OUT", "") or "").split())
    found = changes(reads[1], reads[0], leave_out)
    for change in found:
        status = levels.get(change["kind"])
        if not status:
            continue
        ids = "|".join(value for value in (change["before_id"], change["after_id"]) if value)
        at = "|".join(value for value, used in ((previous_at, change["before_id"]), (newest_at, change["after_id"]))
                      if used)
        rows.append({
            "metric_item": f"change:{change['kind']}:{change['item']}",
            "metric_value": change["after"] or change["before"],
            "metric_unit": CHANGE_UNIT,
            "status": status,
            "message": (f"{change_message(change, previous_at=previous_at, current_at=newest_at)}, "
                        f"source_metric={source}, source_ids={ids}, source_at={at}"),
        })
    stated = ", ".join(f"{kind} {level}" for kind, level in levels.items()) or "none"
    only_in_one, listed_otherwise = not_comparable(reads[1], reads[0])
    new = sorted((only_in_one & set(_made_of(reads[0])[0])) - {SECTIONS_ITEM, "read_as"})
    rows.append(_summary("OK", f"{len(rows)} change(s) reported, {len(found) - len(rows)} of a kind not reported, "
                               f"between the read of {previous_at} and the read of {newest_at} of {source} "
                               f"(reported: {stated})"
                               + (f"; read for the first time, the baseline: {' '.join(new)}" if new else "")
                               + (f"; listed in another way than at the read before, the baseline: {' '.join(sorted(listed_otherwise))}"
                                  if listed_otherwise else "")
                               + (f"; not compared, by the metric's setting: {' '.join(leave_out)}" if leave_out else "")))
    return rows


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
