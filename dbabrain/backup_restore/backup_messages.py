"""A backup's messages, one per step of its run, in the order they happen (0.40.0, 1.374; 2.5.0, item 2.2.0.5).

The operator, 2026-11-15, reading a night's DIFF (translated): *these messages are not quite right. It
should be: 1. backup process start, 2. backup on server_id start, 3. backup on server_id done, 4. copy
file from server_id to repo start, 5. copy done, 6. encrypt start, 7. encrypt done, 8. clear the plain
files from server_id and the repo - done, 9. backup process done.* On 2026-11-16 he decided those steps
for every level alike and added the repository's upkeep as a step of its own.

Since 2.5.0 a step's number and its name are its row's - the list its kind keeps in the store, planned and named
by step 0 (``backup_flow``) - never this module's. Each message is ``<number>. <name>``, and an outcome the name does
not say is put after it: ``5. Copy to REPO done: FAILED``, ``7. Encrypt done: waiting``, ``13. Backup process done:
FAILED at step 6``. Step 1 lists every step after it as step 0 planned it, a step the entry's config switches off
said with the field and the value that do it.

What the chat got before 1.374: no start or end of the process, the repository's *Copy + encrypt started*
before the backup's own *done*, step numbers that were ranges (``2-3``, ``2-5``). Before 2.5.0: a list of the
steps written here (``plan_line``) that a DIFF or a LOG, whose kind has more steps, could not follow.

Words only, as ``restore_messages``: what happened is decided where it happens; nothing here can
fail a backup.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dbabrain.backup_restore.restore_messages import flow, row_said, size_said
from dbabrain.backup_restore.restore_messages import span_said as _span
from dbabrain.backup_restore.restore_messages import when_said as _when
from dbabrain.lib.integrity import chain_gap_said


def _head(row: dict[str, Any], outcome: str = "") -> str:
    """``5. Copy to REPO done`` - the row's number and the name step 0 gave it; ``outcome`` (``FAILED``,
    ``waiting``) what the name does not say. A step no run holds (an entry's upkeep alone) is said by its name."""
    head = f"{row['number']}. {row['name']}" if row.get("number") is not None else str(row["name"])
    return f"{head}: {outcome}" if outcome else head


def process_started(item: Any, row: dict[str, Any], rows: list[dict[str, Any]], *, started_at: str,
                    noted: tuple[str, ...] = ()) -> dict[str, Any]:
    """Step 1: the job, its level and every step after it, as step 0 planned them - one the config switches off with
    the field and the value that do it (Q3). ``noted``: what was decided about the full it stands on
    (``lost_full``)."""
    later = [row_said(item_row) for item_row in rows if int(item_row["number"]) > int(row["number"])]
    return flow(item.backup_id, _head(row),
                [f"{item.server_id} · {item.job} ({item.level}) · started {_when(started_at)}",
                 *noted[:8], *([f"- and {len(noted) - 8} more"] if len(noted) > 8 else []),
                 "steps: " + " · ".join(later)])


def backup_started(item: Any, row: dict[str, Any]) -> dict[str, Any]:
    return flow(item.backup_id, _head(row), [f"{item.job} into {getattr(item, 'backup_dir', '') or 'its backup folder'}"])


def refused(backup_id: str, row: dict[str, Any], error: str) -> dict[str, Any]:
    """A run refused at its step 0 - nothing ran on the host; the next scheduled run plans again."""
    return flow(backup_id, _head(row, "FAILED"),
                [f"❌ {' '.join(str(error).split())[:600]}", "- nothing ran on the host"])


def recover_started(backup_id: str, row: dict[str, Any], found: list[dict[str, Any]]) -> dict[str, Any]:
    """A recover step that found open steps of earlier runs: each with its run, its step and why it failed."""
    lines = [f"⚠ {len(found)} open step(s) of {len({step['backup_run_id'] for step in found})} earlier run(s), "
             "carried on now, oldest first"]
    lines += [f"- run {step['backup_run_id']}, step {step['number']} {step['name']}: "
              f"{' '.join(str(step.get('error_text') or 'failed').split())[:160]}" for step in found[:5]]
    if len(found) > 5:
        lines.append(f"- and {len(found) - 5} more")
    return flow(backup_id, _head(row, "started"), lines)


#: How each outcome of an earlier run is said (``backup_recover.Carried``).
_CARRIED_SAID = {"recovered": "✅ run {run} of {entry}: recovered", "left": "- run {run} of {entry}: still open",
                 "abandoned": "⚠ run {run} of {entry}: abandoned", "failed": "❌ run {run} of {entry}: not recovered"}


def recover_done(backup_id: str, row: dict[str, Any], carried: list[Any]) -> dict[str, Any]:
    """What became of each earlier run a recover step carried on, its steps closed and why where it was not."""
    lines = []
    for one in carried:
        line = _CARRIED_SAID[one.outcome].format(run=one.backup_run_id, entry=one.backup_id)
        if one.steps:
            line += f" - step {', '.join(one.steps)}"
        lines.append(line + (f" - {' '.join(str(one.why).split())[:300]}" if one.why else ""))
    failed = any(one.outcome == "failed" for one in carried)
    return flow(backup_id, _head(row, "FAILED" if failed else "done"),
                [*lines[:12], *([f"- and {len(lines) - 12} more"] if len(lines) > 12 else []),
                 *(["- tonight's backup goes on"] if failed else [])])


def recover_failed(backup_id: str, row: dict[str, Any], error: str) -> dict[str, Any]:
    """A recover step that failed: its recovery stops, tonight's backup goes on (Q4)."""
    return flow(backup_id, _head(row, "FAILED"), [f"❌ {' '.join(str(error).split())[:400]}",
                                                   "- tonight's backup goes on"])


def earlier_run(run: dict[str, Any]) -> str:
    """Whose files a step of an offload pass is about when it is not the run that just ended (2.2.0.12): the run's
    id and when it was taken, from the catalog."""
    return (f"- backup run {run['backup_run_id']}, taken {_when(run.get('started_at'))}"
            f"{' (' + str(run['level']) + ')' if run.get('level') else ''}")


#: What carries an engine's server-level state when it is not SQL Server: a physical backup already holds it.
_METADATA_INSIDE = {
    "postgresql": "pg_basebackup copies the whole cluster, its roles included",
    "oracle": "RMAN takes the controlfile and the spfile with it",
}
#: A script may say what server-level state its backup holds (2.88.28): its result's ``instance_metadata``
#: (output_script_result; an ``INSTANCE_METADATA=<text>`` line until 2.2, 1.620). It is the script that
#: knows - an Oracle export holds users and grants and no controlfile - and what it says wins over the
#: engine's line below.
def _script_said_metadata(stdout: Any) -> str:
    from dbabrain.lib import script_receipt

    results = script_receipt.read(str(stdout or ""), where="backup receipt")["results"]
    said = str((results[-1] if results else {}).get("instance_metadata") or "")
    return " ".join(said.split())[:300]


def metadata_line(item: Any, *, done: bool, server_metadata: Any, stdout: Any = "") -> str:
    """Step 3's line on the instance's metadata - always one (1.5.0, 1.451).

    The operator, 2026-11-15: metadata and certificate steps are always said, a message even when there
    is none. Until 1.5.0 step 3 named the export only when it failed, so a FULL that exported a bundle,
    an entry with it off and a PostgreSQL backup that needs none all read the same - nothing - and on
    2026-11-30 nobody could tell from the chat which servers had a bundle at all.
    """
    db_type = str(getattr(item, "db_type", "") or "").lower()
    said = _script_said_metadata(stdout)
    if said:
        return f"- instance metadata: inside the backup - {said}"
    if db_type == "oracle" and str(getattr(item, "oracle_backup_method", "") or "") in ("exp", "expdp"):
        # RMAN's line below would claim a controlfile and an spfile an export does not hold.
        return ("- instance metadata: inside the export - the users, roles and grants it took; "
                "no controlfile, spfile or password file")
    if db_type in _METADATA_INSIDE:
        return f"- instance metadata: inside the backup - {_METADATA_INSIDE[db_type]}"
    plan = getattr(item, "server_metadata", None)
    if plan is None or not getattr(plan, "enabled", False):
        return "- instance metadata: not exported by this entry (server_metadata off)"
    if not done or not isinstance(server_metadata, dict):
        # The export runs only after a good backup: a fresh bundle beside no backup is worse than none.
        return "- instance metadata: not exported - the backup did not finish (the export follows a finished one)"
    if not server_metadata.get("ok", True):
        return f"⚠ instance metadata export failed: {' '.join(str(server_metadata.get('error') or '').split())[:160]}"
    status = str(server_metadata.get("status") or "").upper()
    warnings = [str(w) for w in (server_metadata.get("warnings") or [])]
    where = ("kept on this node" if not getattr(plan, "repository_path", "")
             else f"carried to {plan.repository_path} with the copy")
    if status == "WARN" and warnings:
        # The gate names before the colon say what to read in the evidence file.
        gates = ", ".join(w.split(":", 1)[0].replace("export.", "") for w in warnings[:5])
        return f"✅ instance metadata exported · {where} · WARN: {gates}"
    return f"✅ instance metadata exported · {where}"


def backup_done(item: Any, row: dict[str, Any], *, result: Any, started_at: str, finished_at: str | None,
                catalog_summary: dict[str, Any] | None, scrub: dict[str, Any] | None,
                anomalies: list[str], markers: list[str], server_metadata: Any,
                chain: dict[str, Any] | None = None, lockdown: dict[str, Any] | None = None,
                chain_broken: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Step 3: when, how many files, verified - and each finding on a line of its own; an Oracle entry
    that records its RMAN chain says whether it was kept (1.380); a lockdown this run engaged, or found
    on, said in the word itself (1.509) - lockdown 3's alert said "gone: 3" and never "lockdown".

    A damaged stored file (2026-12-18) is a line of its own - the file, its database and level, the host's
    words - and so is the chain it breaks; a failed run's unproven log says the chain it breaks
    (``chain_broken``, ``output_chain_gap`` each)."""
    done = result.status == "done"
    files = (catalog_summary or {}).get("files") or 0
    summary = [_span(started_at, finished_at)] + (
        [f"{files} file(s)", f"{(catalog_summary or {}).get('verified', 0)}/{files} hashed and verified"]
        if files else ["no file written"])
    lines = [" · ".join(part for part in summary if part)]
    if not done:
        lines.append(f"❌ {' '.join(str(result.error_text or 'failed').split())[:300]}")
    for gap in (chain_broken or [])[:5]:
        lines.append(f"❌ {chain_gap_said(gap)}")
    if markers:
        lines.append(f"❌ RANSOM MARKERS in {item.backup_dir}: {', '.join(markers[:5])}")
    if lockdown:
        lines.append(f"❌ LOCKDOWN ON (lockdown {lockdown.get('lockdown_id')}"
                     + (", already on" if lockdown.get("already_on") else ", engaged by this run")
                     + ") - no prune, delete at source, overwrite restore or writing SQL until it is turned off")
    if anomalies:
        lines.append("⚠ size far from its history: " + "; ".join(anomalies[:3]))
    if scrub:
        changed, gone = scrub.get("mismatch") or [], scrub.get("missing") or []
        if changed or gone:
            names = ", ".join(str(f.get("file")) for f in [*changed, *gone][:5])
            lines.append(f"❌ stored backups changed: {len(changed)}, gone: {len(gone)} - {names}")
        elif scrub.get("unreadable"):
            lines.append(f"⚠ {len(scrub['unreadable'])} stored file(s) could not be re-read")
        for bad in (scrub.get("damaged") or [])[:5]:
            # Its server read it and its bytes were not there to read (2026-12-18): a backup lost, said once.
            lines.append(f"❌ DAMAGED: {bad['file']['file']} ({bad['database_name']}, {bad['file_type']}) on "
                         f"{bad['file']['server_id']} - {str(bad.get('reason') or '')[:200]}")
            if bad.get("chain_gap"):
                lines.append(f"❌ {chain_gap_said(bad['chain_gap'])}")
            elif bad.get("repository_copy"):
                lines.append("✅ its repository copy is proven and carries it")
            elif bad.get("chain_whole"):
                lines.append(f"✅ {bad['chain_whole']}")
        if len(scrub.get("damaged") or []) > 5:
            lines.append(f"❌ and {len(scrub['damaged']) - 5} more damaged")
        if scrub.get("hashed_late"):
            # Its run's hash step, finished by this pass (2.2, 1.621) within its window, and how late (2.2.0.1):
            # the file goes on to the offload.
            names = ", ".join(f"{f.get('file')} ({f.get('gap_seconds')} s after its backup ended)"
                              for f in scrub["hashed_late"][:3])
            lines.append(f"✅ hash step finished late: {len(scrub['hashed_late'])} - {names} (offloaded next)")
        for gone in (scrub.get("discarded") or [])[:3]:
            # Past its window (2.2.0.1): never proven, so never offloaded - deleted at its source, and the run
            # that stands in for it named (the operator, 2026-12-17).
            head = "⚠ deleted unproven" if gone.get("deleted") else "⚠ unproven, not deleted yet"
            lines.append(f"{head}: {gone.get('file')} - not hashed within late_hash_window_seconds "
                         f"({gone.get('window_seconds')} s; read {gone.get('gap_seconds')} s after its backup ended) - "
                         f"{str(gone.get('reason') or '')[:240]}")
        if scrub.get("unhashed"):
            # Not a change: no checksum was stored to hold it to - and why it could not be taken now.
            first = scrub["unhashed"][0]
            lines.append(f"⚠ stored backups never hashed: {len(scrub['unhashed'])} - {first.get('file')}: "
                         f"{str(first.get('reason') or '')[:200]}")
    lines.append(metadata_line(item, done=done, server_metadata=server_metadata,
                               stdout=getattr(result, "stdout", "")))
    if chain and chain.get("error"):
        # A warning, not a failure (the operator, 2026-11-16: the backup stands): ⚠, as every warning here.
        lines.append(f"⚠ RMAN chain not recorded - {str(chain['error'])[:240]} (a restore from the repository "
                     "needs one recorded by a run from this backup's level 0 on)")
    elif chain:
        lines.append(f"✅ RMAN chain recorded: {chain.get('piece_count', 0)} piece(s) - what a restore from the repository copies")
    return flow(item.backup_id, _head(row, "" if done else "FAILED"), lines)


def copy_started(backup_id: str, row: dict[str, Any], *, files: int, size_bytes: int, directory: bool = False,
                 again: bool = False) -> dict[str, Any]:
    size = size_said(size_bytes) or "0 bytes"
    return flow(backup_id, _head(row, "again" if again else ""),
                [f"{files} file(s), {size}"
                 + (" (a base backup directory: its size is read as it is copied)" if directory else "")])


def copy_done(backup_id: str, row: dict[str, Any], copied: dict[str, Any], *, repository: str, left: int = 0,
              bundle: dict[str, Any] | None = None, bundle_left_on_node: bool = False) -> dict[str, Any]:
    bad = copied.get("failed") or []
    title = _head(row, "FAILED" if bad else "" if not left else "in part")
    lines = [f"{'❌' if bad else '✅'} {copied.get('verified', 0)}/{copied.get('files', 0)} file(s) · "
             "bytes + SHA-256 = server" + (f" - {bad[0]}"[:300] if bad else "")]
    if bundle:
        # The instance's metadata bundle, carried beside the backup (1.376) - sealed, never in the clear.
        lines.append(f"❌ instance metadata bundle not carried to {bundle.get('path')} - {bundle['error']}"[:400]
                     if bundle.get("error") else
                     f"✅ instance metadata bundle -> {bundle.get('path')} · sealed (age key #{bundle.get('key_id')})")
    elif bundle_left_on_node:
        # Exported but not carried (1.5.0, 1.449/1.451): the bundle is lost with the node, and a restore
        # elsewhere reading `source: "repository"` finds nothing - said where the copy is said.
        lines.append(f"⚠ instance metadata bundle not carried to {repository} - it is kept on this node only "
                     "(state server_metadata.repository_path to carry it)")
    if left:
        lines.append(f"- {left} more file(s) of this backup go in the next pass (offload_files_per_pass)")
    return flow(backup_id, title, lines)


def encrypt_started(backup_id: str, row: dict[str, Any], *, on_the_way: bool) -> dict[str, Any]:
    return flow(backup_id, _head(row),
                ["age, on the way - each file sealed as it is copied" if on_the_way
                 else "age, at the repository - each proven copy sealed, then its plain copy removed"])


def encrypt_done(backup_id: str, row: dict[str, Any], encrypted: dict[str, Any], *, key_until: str = "",
                 waiting: int = 0, repository: str = "") -> dict[str, Any]:
    """The encryption's end. ``waiting``: files an earlier pass's ``age`` is still writing on the repository - not a
    failure; this pass ends, and the pass that finishes them says this step again (the operator, 2026-11-16)."""
    bad = encrypted.get("failed") or []
    if waiting and not bad:
        return flow(backup_id, _head(row, "waiting"),
                    [f"⏳ {waiting} file(s) still being encrypted on {repository or 'the repository'} by an earlier "
                     "pass - this step and the plain files finish in a later pass",
                     f"✅ {encrypted.get('encrypted', 0)} sealed so far" if encrypted.get("encrypted") else ""])
    return flow(backup_id, _head(row, "FAILED" if bad else ""),
                [f"{'❌' if bad else '✅'} {encrypted.get('encrypted', 0)}/{encrypted.get('rows', 0)} file(s) · "
                 f"age key #{encrypted.get('key_id')}" + (f" (encrypts until {key_until[:10]})" if key_until else "")
                 + " · decrypted back = server" + (f" - {bad[0]}"[:300] if bad else "")])


def plain_cleared(backup_id: str, row: dict[str, Any], *, server_id: str, delete_source: bool, released: dict[str, Any] | None,
                  own_files: int, own_released: int, repository: str, repository_plain: int | None,
                  locked: bool = False, waiting: bool = False) -> dict[str, Any]:
    """THIS backup's plain files - at the source and at the repository - as found, not assumed. Earlier backups'
    files are the repository upkeep's."""
    bad = (released or {}).get("refused") or []
    lines = []
    if not delete_source:
        lines.append(f"- at the source: kept on {server_id} (offload_delete_source false)")
    elif locked:
        lines.append(f"- at the source: kept on {server_id} - the lockdown is on; deleted once it is off")
    else:
        kept = own_files - own_released
        lines.append(f"{'❌' if bad else '✅'} at the source: {own_released} of {own_files} deleted on {server_id}, "
                     "file by file" + (f"; {kept} kept - the newest chain stays on the server" if kept and not bad else "")
                     + (f" - {bad[0]}"[:300] if bad else ""))
    if repository_plain is None:
        lines.append(f"- at {repository}: kept plain (encryption off for this entry)")
    elif repository_plain and waiting:
        lines.append(f"⏳ at {repository}: {repository_plain} file(s) of this backup still plain - cleared once its "
                     "encryption is done, in a later pass")
    elif repository_plain:
        lines.append(f"❌ at {repository}: {repository_plain} file(s) of this backup still plain")
    else:
        lines.append(f"✅ at {repository}: no plain file of this backup - each is .age")
    if waiting and repository_plain:
        return flow(backup_id, _head(row, "waiting"), lines)
    failed = bool(bad) or bool(repository_plain)
    return flow(backup_id, _head(row, "NOT all" if failed else ""), lines)


def repository_upkeep(backup_id: str, row: dict[str, Any], *, server_id: str, repository: str, offload: Any,
                      earlier_released: int = 0, release_refused: list[str] | None = None,
                      expired: dict[str, Any] | None = None, late: dict[str, Any] | None = None,
                      check: dict[str, Any] | None = None, error: str = "") -> dict[str, Any]:
    """The upkeep (a step of its own, the operator, 2026-11-16): what the pass did besides this backup - earlier backups
    released at the source, copies past their retention, copies sealed late, the repository check. Each
    part says its work, ``nothing``, or ``off`` as its config has it; sent alone by a pass that copied no
    backup."""
    lines = []
    refused = release_refused or []
    if not getattr(offload, "delete_source", False):
        lines.append("- earlier backups at the source: off (offload_delete_source false)")
    elif earlier_released or refused:
        lines.append(f"{'❌' if refused else '✅'} earlier backups at the source: {earlier_released} file(s) deleted on "
                     f"{server_id}, no longer the newest chain" + (f" - {refused[0]}"[:300] if refused else ""))
    else:
        lines.append("- earlier backups at the source: nothing")
    shortest = getattr(offload, "shortest_retention", None)
    if callable(shortest) and shortest() is None:
        lines.append("- retention: off (offload_retention keeps every copy)")
    elif expired and (expired.get("expired") or expired.get("refused")):
        bad = expired.get("refused") or []
        lines.append(f"{'❌' if bad else '✅'} retention: {expired.get('expired', 0)} copy(ies) past their window "
                     f"deleted on {repository}" + (f" - {bad[0]}"[:300] if bad else ""))
    else:
        lines.append("- retention: nothing past its window")
    if not getattr(offload, "encrypt", False):
        lines.append("- late encryption: off (offload_encrypt false)")
    elif late and (late.get("encrypted") or late.get("failed")):
        bad = late.get("failed") or []
        lines.append(f"{'❌' if bad else '✅'} late encryption: {late.get('encrypted', 0)} earlier copy(ies) sealed on "
                     f"{repository}" + (f" - {bad[0]}"[:300] if bad else ""))
    else:
        lines.append("- late encryption: nothing")
    if not getattr(offload, "repository_check", False):
        lines.append("- repository check: off (offload_repository_check false)")
    elif not check:
        lines.append("- repository check: not run")
    elif check.get("skipped"):
        lines.append("- repository check: next pass (another offload of this server is writing there)")
    else:
        lines.append(f"✅ repository check: clean · {check.get('files', 0)} file(s)" if check.get("clean")
                     else f"❌ repository check: {check.get('message', '')}"[:400])
    if error:
        lines.append(f"❌ {error}"[:400])
    failed = bool(error) or any(line.startswith("❌") for line in lines)
    return flow(backup_id, _head(row, "FAILED" if failed else ""), lines)


def export_warnings(server_metadata: Any) -> list[str]:
    """What the process's last step names of its backup's instance metadata export: nothing when it worked or was not asked for,
    a line when it failed (2.2.0.3). ``server_metadata`` is the run's ``output_server_metadata_summary``.

    The two SQL Server FULLs of 2026-12-16/17 lost their export, and step 10 said *Backup process done* with no
    word of it - a reader of the last message alone could not know the bundle beside the backup was older."""
    if not isinstance(server_metadata, dict) or server_metadata.get("ok", True):
        return []
    why = " ".join(str(server_metadata.get("error") or "").split())[:200]
    return [f"⚠ instance metadata not exported{f' - {why}' if why else ''} (the backup stands; its backup's end "
            "says it)"]


def process_done(backup_id: str, row: dict[str, Any], *, started_at: Any, finished_at: Any, failed_step: Any = None,
                 where: list[str] | None = None, later: str = "", error: str = "",
                 warnings: list[str] | None = None) -> dict[str, Any]:
    """The process's last step: the whole process, from step 1's start; where the backup is now; what a later pass finishes;
    what an earlier step warned of that the backup stands despite (``warnings``, :func:`export_warnings`)."""
    lines = [_span(started_at, finished_at)]
    lines.extend(where or [])
    lines.extend(warnings or [])
    if later:
        lines.append(f"⏳ {later}")
    if error:
        lines.append(f"❌ {error}"[:400])
    return flow(backup_id, _head(row, f"FAILED at step {failed_step}" if failed_step is not None else ""), lines)
