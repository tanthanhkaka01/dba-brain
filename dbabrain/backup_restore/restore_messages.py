"""A restore's messages, built from the rows of its run (2.5.0, item 2.2.0.5).

The operator, 2026-11-15: *a restore's messages step by step, concrete, like the backup's - each log one message;
full and diff two messages each, a start and a done; the metadata and the certificate always a message, also when
there is none*. Since 2.5.0 a step's number and its name are its row's (``run_steps``, written by step 0 from its
kind's list - ``restore_flow``): nothing here numbers or names a step. An SQL Server restore reads::

    APP_TO_DRILL · 1. Restore process started
    SRC-01 -> DRILL-01 · to the newest backup
    2 Copy to DRILL-01 · 3 Instance metadata before the restore (off: server_metadata.enabled is false) · ...

    APP_TO_DRILL · 2. Copy to DRILL-01 started / done
    APP_TO_DRILL · 4. Encryption key: none
    APP_TO_DRILL · 5.1 Restore FULL APPDB_COPY started / done
    APP_TO_DRILL · 7.1 Restore LOG APPDB_LOG_0001.trn done        (one per file)
    APP_TO_DRILL · 8. Check started / done
    APP_TO_DRILL · 10. Plain files cleared
    APP_TO_DRILL · 11. Restore process done                       (when it ran, with its zone)

A step that applies files is named by the file types it applies, as step 0 read them (2.2.0.4; 2.2, 1.654 - the
operator, 2026-12-16: *don't hard code, take it from the file types used*). A step that has nothing to act on is still
said, with the reason its plan gave; a step the entry switches off, with the field and its value.

Each function answers the two metadata keys ``events._format_flow_message`` renders - ``flow_title``
and ``flow_lines``. Words only, read by ``workflow._RestoreSay`` alone: what happened is decided where it
happens (``restore_flow``'s run functions); nothing here can fail a restore.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib.timezone import format_display_text

def size_said(size_bytes: Any) -> str:
    """A number of bytes as a person reads it: ``104.5 MB``; ``""`` for none."""
    try:
        size = float(size_bytes)
    except (TypeError, ValueError):
        return ""
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} bytes" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def flow(restore_id: str, title: str, lines: list[str], *, telegram: bool = True) -> dict[str, Any]:
    """The flow fields of one message; ``telegram`` false keeps a short step's start off Telegram."""
    fields: dict[str, Any] = {"flow_title": f"{restore_id} · {title}",
                              "flow_lines": [" ".join(str(line).split()) for line in lines if str(line).strip()]}
    if not telegram:
        fields["telegram"] = False
    return fields


def _took(started_at: Any, finished_at: Any, seconds: int | None) -> str:
    """When the process ran, with its zone, and how long: ``2026-12-16 16:47:43 +07 → 19:08:00 +07 · 8416 s``
    (ORD 531, item 10: the last message said only ``8416 s``)."""
    return " · ".join(part for part in (span_said(started_at, finished_at),
                                        f"{seconds} s" if seconds is not None else "") if part)


def finished(restore_id: str, *, status: str, copy_only: bool = False, restored: dict[str, Any] | None = None,
             warnings: list[str] | None = None, error: str = "", seconds: int | None = None,
             started_at: Any = None, finished_at: Any = None) -> dict[str, Any]:
    """The END or ERROR message: what went in, whether it opened, where it stopped - or why it failed."""
    said = restored or {}
    noun = "Copy only" if copy_only else "Restore"
    took = _took(started_at, finished_at, seconds)
    if status != "done":
        return flow(restore_id, f"{noun} FAILED", [f"❌ {error or 'failed'}"[:1500], took])
    lines = []
    if copy_only:
        lines.append("✅ the files are staged and proven on the target - nothing restored")
    for label, key in (("restored", "restored"), ("checked", "verified"), ("stopped", "landed"),
                       ("continued", "continued"), ("plain files deleted", "plain_deleted")):
        if said.get(key):
            lines.append(f"{'↪' if key == 'continued' else '✅'} {label}: {said[key]}")
    lines.extend(f"⚠ {warning}" for warning in warnings or [])
    if took:
        lines.append(took)
    return flow(restore_id, f"{noun} done" + (" with a warning" if warnings else ""), lines)


def when_said(text: Any) -> str:
    """A stored moment as a person reads it, with its zone: ``2026-11-15 03:00:16 +07``."""
    return format_display_text(str(text)) if text else ""


def span_said(started_at: Any, finished_at: Any) -> str:
    """``2026-11-15 03:00:16 +07 → 03:08:27 +07`` - the end's date left out when it is the start's."""
    start, end = when_said(started_at), when_said(finished_at)
    if not start or not end:
        return start or end
    return f"{start} → {end[11:] if end[:10] == start[:10] else end}"




# --------------------------------------------------------------------------- #
# A step's words, from its row (2.5.0, item 2.2.0.5)
# --------------------------------------------------------------------------- #
def _head(row: dict[str, Any]) -> str:
    """``5. Restore FULL`` - the row's number and the name step 0 gave it."""
    return f"{row['number']}. {row['name']}"


def _sub(row: dict[str, Any], k: int) -> str:
    """``5.2 Restore FULL`` - the ``k``-th database or file a step applies, numbered under it."""
    return f"{row['number']}.{k} {row['name']}"


def row_said(row: dict[str, Any], *, detail: bool = False) -> str:
    """One planned step as step 1 lists it: ``6 Restore DIFF``; one switched off with the field and value that do it;
    one with nothing to act on with the reason its plan gave. ``detail`` (a dry run): with what a metadata step
    replays and from where - the one plan whose facts a reader cannot see from the step's name (1.489)."""
    said = f"{row['number']} {row['name']}"
    replays = row["plan"]["facts"].get("replays") if detail else None
    if replays and row.get("state") != "off":
        said = f"{said} - {replays}"
    if row.get("state") == "off":
        return f"{said} (off: {row['off_field']} is {row['off_value']})"
    if row.get("carried_from") is not None:
        return f"{said} (carried over from run {row['carried_from']})"
    if row.get("reason"):
        return f"{said} (none: {row['reason']})"
    return said


def process_started(restore_id: str, row: dict[str, Any], rows: list[dict[str, Any]], *, source: str, target: str,
                    moment: str, from_repository: bool = False, started_at: Any = None) -> dict[str, Any]:
    """Step 1: where from, where to, to when - and every step after it, as step 0 planned them."""
    where = (f"{source} -> {target or source}" + (" · from the repository" if from_repository else "")
             + (f" · started {when_said(started_at)}" if started_at else ""))
    later = [row_said(item) for item in rows if int(item["number"]) > int(row["number"])]
    return flow(restore_id, _head(row),
                [f"{where} · {'to ' + moment if moment else 'to the newest backup'}", "steps: " + " · ".join(later)])


def off(restore_id: str, row: dict[str, Any]) -> dict[str, Any]:
    """A step the entry switches off - said, with the field and the value that do it."""
    return flow(restore_id, f"{_head(row)}: off", [f"- {row['off_field']} is {row['off_value']} on the entry"])


def carried(restore_id: str, row: dict[str, Any]) -> dict[str, Any]:
    """A step an earlier run of the entry did, carried over by the run that carries it on - said, never repeated
    (2.5.0, 2.2.0.5 S4)."""
    return flow(restore_id, f"{_head(row)}: carried over", [f"- done by run {row['carried_from']}; not repeated"])


def none(restore_id: str, row: dict[str, Any], reason: str) -> dict[str, Any]:
    """A step that has nothing to act on in this restore - still said, with why (the operator, 2026-11-15)."""
    return flow(restore_id, f"{_head(row)}: none", [f"- {reason}"])


def copy_step(restore_id: str, row: dict[str, Any], *, event: str, transferred: dict[str, Any] | None = None,
              from_repository: bool = False, source: str = "") -> dict[str, Any]:
    if event == "start":
        return flow(restore_id, f"{_head(row)} started",
                    [f"from the repository: the encrypted copies of {source}, decrypted on the way" if from_repository
                     else f"from {source}: the backup files, each proven on arrival"])
    done = transferred or {}
    parts = [f"✅ {done.get('copied', 0)} file(s)", (size_said(done.get("bytes_copied")) or "0 bytes")]
    if done.get("encrypted"):
        parts.append("decrypted from the repository's encrypted copies")
    parts.append("bytes + SHA-256 proven")
    if done.get("skipped"):
        parts.append(f"{done['skipped']} already there and proven")
    if done.get("removed_absent_at_source"):
        parts.append(f"{done['removed_absent_at_source']} removed (gone at the source)")
    lines = [" · ".join(parts)]
    if done.get("written_after_the_plan"):
        lines.append(f"⚠ {len(done['written_after_the_plan'])} file(s) written at the source after the plan "
                     "were left there")
    return flow(restore_id, f"{_head(row)} done", lines)


def metadata_step(restore_id: str, row: dict[str, Any], *, report: dict[str, Any]) -> dict[str, Any]:
    """Instance metadata before or after: replayed, not restored and why, or FAILED (a warning: the databases
    stand)."""
    status = str(report.get("status") or "")
    if status == "OFF":
        return flow(restore_id, f"{_head(row)}: not restored", [f"- {report.get('reason')}"])
    warnings = [str(w) for w in report.get("warnings") or []]
    # What was replayed, artifact by artifact, and where the whole report is (1.5.0, 1.488).
    replayed = [f"- {item}" for item in report.get("replayed") or []]
    # What it left out on purpose and why (2.7.0.9): the Agent jobs of databases the restore did not land.
    replayed += [f"- left out: {item}" for item in report.get("left_out") or []]
    evidence = [f"- evidence: {report['evidence_file']}"] if report.get("evidence_file") else []
    if report.get("ok", True) and status != "SKIPPED":
        return flow(restore_id, f"{_head(row)} done",
                    [f"✅ replayed onto {report.get('target') or 'the target'}"
                     + (f" · {report['status']}" if report.get("status") else "")]
                    + replayed
                    # Each WARN said, not only its word: what was skipped and why.
                    + [f"⚠ {warning}" for warning in warnings] + evidence)
    # A failure says what failed and why (the drill of 2026-12-01 said only "blocked by replay.logins").
    failures = [f"❌ {' '.join(str(item).split())[:500]}" for item in report.get("failures") or []]
    return flow(restore_id, f"{_head(row)} FAILED",
                [f"❌ {' '.join(str(report.get('error') or status or 'not replayed').split())[:300]}"]
                + failures + replayed + [f"⚠ {warning}" for warning in warnings] + evidence
                + ["- the restore itself is unaffected"])


def certificate_step(restore_id: str, row: dict[str, Any], *, result: dict[str, Any]) -> dict[str, Any]:
    return flow(restore_id, f"{_head(row)} restored",
                [f"✅ certificate {result.get('name')} from the vault of dbabrain, imported on the target; "
                 "its files removed"])


def _chain_said(facts: dict[str, Any]) -> str:
    database, landing = str(facts.get("database") or ""), str(facts.get("landing") or "")
    if not database and not landing:
        said = str(facts.get("summary") or facts.get("op") or "a step")
    else:
        said = database if not landing or landing.lower() == database.lower() else f"{database} as {landing}"
        files = facts.get("files") or []
        if files:
            said += f": {', '.join(files[:3])}" + (f" (+{len(files) - 3})" if len(files) > 3 else "")
    ends = facts.get("finished") or []
    if len(ends) == 1:
        said += f" (backup finished {ends[0]})"
    elif ends:
        said += f" (backups finished {ends[0]} .. {ends[-1]})"
    if facts.get("stopat"):
        said += f", stopped at {facts['stopat']}"
    if landing:
        said += " - recovered, the database is open" if facts.get("recovered") else " - left restoring for the next step"
    if facts.get("no_log"):
        # Why no log follows (2.90.09): the logs after it are empty, or the moment needs none.
        said += f" ({facts['no_log']})"
    return said


def chain_step(restore_id: str, row: dict[str, Any], k: int, *, event: str, facts: dict[str, Any],
               seconds: int | None = None) -> dict[str, Any]:
    """``5.1 Restore FULL APPDB started`` / ``... done`` - each database its own pair (the operator, 2026-11-15)."""
    who = str(facts.get("landing") or facts.get("database") or "").strip()
    title = f"{_sub(row, k)}" + (f" {who}" if who else "") + (" started" if event == "start" else " done")
    if event == "start":
        return flow(restore_id, title, [_chain_said(facts)])
    return flow(restore_id, title, [f"✅ {_chain_said(facts)}" + (f" · {seconds} s" if seconds is not None else "")])


def log_step(restore_id: str, row: dict[str, Any], k: int, *, event: str = "done", facts: dict[str, Any],
             seconds: int | None = None, reason: str = "") -> dict[str, Any]:
    """``7.3 Restore LOG APPDB_LOG_0003.trn done`` - one message per file, numbered under its step; ``event``
    ``done``, or ``skipped`` (a share's file out of the chain)."""
    files = facts.get("files") or []
    name = files[0] if len(files) == 1 else f"{len(files)} files" if files else "WAL replay"
    word = {"done": "done", "skipped": "skipped"}.get(event, "FAILED")
    mark = {"done": "✅", "skipped": "↷"}.get(event, "❌")
    position = f" ({facts['log_number']} of {facts['log_total']} logs)" if facts.get("log_total") else ""
    return flow(restore_id, f"{_sub(row, k)} {name} {word}",
                [f"{mark} {_chain_said(facts)}{position}" + (f" · {seconds} s" if seconds is not None else ""),
                 f"- {reason}"[:300] if reason else ""])


def check_step(restore_id: str, row: dict[str, Any], *, event: str, checked: Any = None,
               failed: Any = None) -> dict[str, Any]:
    if event == "start":
        return flow(restore_id, f"{_head(row)} started", ["each restored database: can it be opened, is it consistent"])
    bad = int(failed or 0)
    return flow(restore_id, f"{_head(row)} {'done' if not bad else 'FAILED'}",
                [f"{'❌' if bad else '✅'} {checked} database(s) checked, {bad} unusable"])


def plain_step(restore_id: str, row: dict[str, Any], *, target: str, cleaned: dict[str, Any]) -> dict[str, Any]:
    """The copies this entry staged on the target - deleted now the databases are checked - and the staged backups
    past retention."""
    plain, pruned, kept = cleaned.get("plain"), cleaned.get("pruned") or {}, int(cleaned.get("kept") or 0)
    lines = []
    if plain is not None:
        whole = not plain.get("error") and int(plain.get("deleted", 0)) + int(plain.get("already_gone", 0)) \
            >= int(plain.get("plain_files", 0))
        lines.append(f"{'✅' if whole else '❌'} {plain.get('deleted', 0)} of {plain.get('plain_files', 0)} plain file(s) "
                     f"deleted on {target} ({size_said(plain.get('bytes_deleted')) or '0 bytes'})"
                     # What "deleted" was proven by (1.510, G-04), said where the count is.
                     + (", each held to its catalogued size and sha256, then read back gone" if plain.get("deleted") else "")
                     + (f", {plain['earlier_runs']} of them left by an earlier run" if plain.get("earlier_runs") else "")
                     + (f" - {plain['error']}"[:600] if plain.get("error") else ""))
        if plain.get("record_error"):
            lines.append(f"❌ not recorded in the catalog - {plain['record_error']}"[:400])
    else:
        lines.append("- nothing was decrypted or staged plain for this restore")
    lines.append(f"{'❌' if pruned.get('error') else '-'} staged backups past retention: {pruned.get('pruned', 0)} removed"
                 + (f" (not run: {pruned.get('reason')})" if pruned.get("ran") is False else "")
                 + (f", {kept} kept - not in the catalog" if kept else "")
                 + (f" - {pruned['error']}"[:300] if pruned.get("error") else ""))
    failed = any(line.startswith("❌") for line in lines)
    return flow(restore_id, _head(row) + (" - NOT all" if failed else ""), lines)


def left_said(left: dict[str, Any] | None) -> str:
    """What a failed run left on the target (2.2.0.8): its plain files, where they are, and what deletes them."""
    if not left:
        return ""
    if left.get("error"):
        return f"⚠ plain files left on the target: unknown - {left['error']}"
    return (f"⚠ {left['files']} plain file(s) left on {left['target']}:{', '.join(left['folders'])} "
            f"({size_said(left['bytes']) or '0 bytes'}) - the next run of {left['restore_id']} that works deletes them")


def process_done(restore_id: str, *, status: str, last: dict[str, Any] | None, failed_at: dict[str, Any] | None,
                 copy_only: bool = False, restored: dict[str, Any] | None = None, warnings: list[str] | None = None,
                 error: str = "", seconds: int | None = None, started_at: Any = None, finished_at: Any = None,
                 after_step: bool = False, left: dict[str, Any] | None = None) -> dict[str, Any]:
    """The last step: what went in, whether it opened, where it stopped - or the step it failed at, and why, and the
    plain files it left (2.2.0.8). ``last``: the kind's last row (``None`` when the run failed before step 0 wrote
    its rows); ``failed_at``: the row a failure stopped in.

    ``after_step``: the step had said itself done and the failure came after it - *FAILED after step 10*, not
    *at step 10* (run 21577 deleted its 409 files in step 10 and was said FAILED at it, 2026-12-16)."""
    said = finished(restore_id, status=status, copy_only=copy_only, restored=restored, warnings=warnings,
                    error=error, seconds=seconds, started_at=started_at, finished_at=finished_at)
    noun = "Copy only process" if copy_only else "Restore process"
    number = f"{last['number']}. " if last is not None else ""
    if status != "done":
        at = int(failed_at["number"]) if failed_at is not None else 0
        title = f"{number}{noun} FAILED {'after' if after_step else 'at'} step {at}"
        lines = list(said["flow_lines"])
        if left_said(left):
            lines.insert(1, left_said(left))
        return {**said, "flow_title": f"{restore_id} · {title}", "flow_lines": lines}
    return {**said, "flow_title": f"{restore_id} · {_head(last) if last is not None else noun + ' done'}"
            + (" with a warning" if warnings else "")}
