"""The first restore by hand that may replace what a target holds names that target.

An entry with ``overwrite_existing: true`` replaces the databases of its target. Once it has restored there, its next
run does what the last one did. The first time nobody has seen it: a wrong ``target_server_id`` in a new entry is found
when the databases of the wrong server are gone. So the person who runs it states the target's ``server_id`` a second
time, from their own head and not from the entry.

Asked of a run by hand alone. The schedule runs what was registered and has nobody to ask; a dry run and a copy only
replace no database. What the entry did before is read from the backup catalog by the caller - this is the rule.
"""

from __future__ import annotations

FIELD = "confirm_target"
OPTION = "--confirm-target"


def is_asked(*, overwrite_existing: bool, copy_only: bool, dry_run: bool, restored_before: bool) -> bool:
    """Whether this run has to be told its target's name."""
    return bool(overwrite_existing) and not copy_only and not dry_run and not restored_before


def refusal(*, restore_id: str, target_server_id: str, typed: str, asked: bool) -> str:
    """Why this run does not start, or "". A name that was typed is held to the entry whether or not it was asked
    for: whoever types another server's name believes that this entry restores there."""
    typed = str(typed or "").strip()
    if typed and typed != target_server_id:
        return (f"{restore_id}: {FIELD} says {typed}, and this entry restores onto {target_server_id}. "
                "Nothing was copied or restored.")
    if asked and not typed:
        return (f"{restore_id}: this entry may replace databases of {target_server_id} (overwrite_existing: true) "
                f"and has not restored there before. Say the target's server_id to go on - {OPTION} "
                f"{target_server_id} with restore-workflow, \"{FIELD}\": \"{target_server_id}\" in the request of "
                "restore-by-id or run-restore. Its dry run shows what it would replace. "
                "Nothing was copied or restored.")
    return ""
