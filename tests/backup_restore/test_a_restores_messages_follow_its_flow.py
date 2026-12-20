"""A restore's messages say each of its steps in words a person reads (0.39.0, 1.370; 0.40.0, 1.375).

The operator, 2026-11-13: *restore is like backup - it must message every step of its flow the same
way; restore has restore full -> diff -> log as well, a message for each.* And 2026-11-15: *step by step,
concrete* - confirmed 2026-11-16. These are their words (``restore_messages``, read by the workflow alone). Since
2.5.0 (2.2.0.5) a step's number and its name are its row's - written by step 0 from the kind's list in the store - so
each word here is said of a row; which step is said when, and to whom, is held in
``test_a_restores_messages_follow_its_steps_and_its_notify.py``.
"""

from __future__ import annotations

import re

from dbabrain.backup_restore import events, restore_messages as M


def _row(number, name, *, state="planned", off_field=None, off_value=None, reason=None):
    """A row of a run as step 0 writes it - what every message is numbered and named by."""
    return {"number": number, "name": name, "state": state, "off_field": off_field, "off_value": off_value,
            "reason": reason}


START, COPY, BEFORE, KEY = (_row(1, "Restore process started"), _row(2, "Copy to DRILL-01"),
                            _row(3, "Instance metadata before the restore"), _row(4, "Encryption key"))
FULL, DIFF, LOG, CHECK = (_row(5, "Restore FULL"), _row(6, "Restore DIFF"), _row(7, "Restore LOG"), _row(8, "Check"))
AFTER, PLAIN, DONE = (_row(9, "Instance metadata after the restore"), _row(10, "Plain files cleared"),
                      _row(11, "Restore process done"))
ROWS = [_row(0, "Plan"), START, COPY, BEFORE, KEY, FULL, DIFF, LOG, CHECK, AFTER, PLAIN, DONE]


def _text(fields, level="logging"):
    return events._format_telegram_message(level=level, message="the older words", metadata={
        "command": "restore-workflow", "restore_id": "R", **fields})


# --------------------------------------------------------------------------- #
# The formatter
# --------------------------------------------------------------------------- #
def test_a_restore_message_that_states_its_flow_is_rendered_as_one():
    text = _text(M.check_step("APP_TO_DRILL", CHECK, event="done", checked=1, failed=0))

    first, *lines = text.splitlines()
    assert first.split("|", 2)[0] == "LOGGING" and first.endswith("APP_TO_DRILL · 8. Check done")
    assert lines == ["✅ 1 database(s) checked, 0 unusable"]
    assert "restore_mode=" not in text and "the older words" not in text


def test_a_restore_message_that_states_none_keeps_the_older_shape():
    """An event built elsewhere that states no flow reads as before."""
    text = events._format_telegram_message(level="logging", message="Restore R started.", metadata={
        "command": "restore-workflow", "phase": "START", "restore_id": "R"})

    assert "restore_id=R" in text and "restore_mode=" in text


# --------------------------------------------------------------------------- #
# Each step's words
# --------------------------------------------------------------------------- #
def test_the_start_says_from_where_to_where_to_which_point_and_every_step_its_rows_hold():
    rows = [*ROWS[:3], {**BEFORE, "state": "off", "off_field": "server_metadata.enabled", "off_value": "false"},
            {**KEY, "reason": "the backup is not encrypted - no certificate to import"}, *ROWS[5:]]
    fields = M.process_started("R", START, rows, source="SRC-01", target="DRILL-01", moment="", from_repository=True)

    assert fields == {"flow_title": "R · 1. Restore process started",
                      "flow_lines": ["SRC-01 -> DRILL-01 · from the repository · to the newest backup",
                                     "steps: 2 Copy to DRILL-01 · 3 Instance metadata before the restore (off: "
                                     "server_metadata.enabled is false) · 4 Encryption key (none: the backup is not "
                                     "encrypted - no certificate to import) · 5 Restore FULL · 6 Restore DIFF · "
                                     "7 Restore LOG · 8 Check · 9 Instance metadata after the restore · 10 Plain "
                                     "files cleared · 11 Restore process done"]}
    assert "to 2026-11-12 08:30:00" in M.process_started("R", START, ROWS, source="S", target="T",
                                                         moment="2026-11-12 08:30:00")["flow_lines"][0]


def test_the_copy_says_how_much_went_where_and_how_it_was_proven():
    done = M.copy_step("R", COPY, event="done", transferred={
        "copied": 48, "bytes_copied": 109_576_192, "skipped": 3, "encrypted": True, "removed_absent_at_source": 2,
        "written_after_the_plan": ["x.trn"]})

    assert done["flow_title"] == "R · 2. Copy to DRILL-01 done"
    assert done["flow_lines"] == [
        "✅ 48 file(s) · 104.5 MB · decrypted from the repository's encrypted copies · bytes + SHA-256 proven · "
        "3 already there and proven · 2 removed (gone at the source)",
        "⚠ 1 file(s) written at the source after the plan were left there"]
    assert M.copy_step("R", COPY, event="start", from_repository=True, source="SRC")["flow_lines"] == [
        "from the repository: the encrypted copies of SRC, decrypted on the way"]


def test_each_full_and_diff_is_a_start_and_a_done_named_by_its_database():
    facts = {"database": "APPDB", "landing": "APPDB_COPY", "files": ["F.bak"], "finished": ["2026-11-12 04:35:48"]}

    assert M.chain_step("R", FULL, 1, event="start", facts=facts) == {
        "flow_title": "R · 5.1 Restore FULL APPDB_COPY started",
        "flow_lines": ["APPDB as APPDB_COPY: F.bak (backup finished 2026-11-12 04:35:48) - left restoring for the next step"]}
    assert M.chain_step("R", DIFF, 2, event="done", facts=facts, seconds=41)["flow_title"] == \
        "R · 6.2 Restore DIFF APPDB_COPY done"


def test_a_step_that_has_nothing_to_act_on_is_said_with_why():
    assert M.none("R", DIFF, "the chain holds no file for restore-diff - nothing to apply") == {
        "flow_title": "R · 6. Restore DIFF: none",
        "flow_lines": ["- the chain holds no file for restore-diff - nothing to apply"]}


def test_a_step_switched_off_is_said_with_the_field_and_value_that_do_it():
    off = {**BEFORE, "state": "off", "off_field": "server_metadata.enabled", "off_value": "false"}

    assert M.off("R", off) == {"flow_title": "R · 3. Instance metadata before the restore: off",
                               "flow_lines": ["- server_metadata.enabled is false on the entry"]}


def test_the_metadata_and_the_certificate_are_said_either_way():
    assert M.metadata_step("R", BEFORE, report={"status": "OFF", "reason": "server_metadata is off"}) == {
        "flow_title": "R · 3. Instance metadata before the restore: not restored",
        "flow_lines": ["- server_metadata is off"]}
    failed = M.metadata_step("R", AFTER, report={"ok": False, "error": "login failed"})
    assert failed["flow_title"] == "R · 9. Instance metadata after the restore FAILED"
    assert M.certificate_step("R", KEY, result={"status": "imported", "name": "BackupCert"})["flow_title"] == \
        "R · 4. Encryption key restored"


def test_a_replay_that_warned_says_each_warning_not_only_its_word():
    # The 1.376 drill, 2026-11-16: "replayed onto the target · WARN" and nothing more.
    said = M.metadata_step("R", BEFORE, report={
        "ok": True, "status": "WARN", "target": "SQL-T",
        "warnings": ["replay.secrets: 1 secret reference(s) are not in the secret store; skipped linked_servers",
                     "replay.logins: 5 ok, 0 failed, 2 unsupported on this edition"]})
    assert said["flow_title"] == "R · 3. Instance metadata before the restore done"
    assert said["flow_lines"] == [
        "✅ replayed onto SQL-T · WARN",
        "⚠ replay.secrets: 1 secret reference(s) are not in the secret store; skipped linked_servers",
        "⚠ replay.logins: 5 ok, 0 failed, 2 unsupported on this edition"]


def test_a_check_that_found_an_unusable_database_is_not_titled_done():
    bad = M.check_step("R", CHECK, event="done", checked=3, failed=1)

    assert bad["flow_title"] == "R · 8. Check FAILED"
    assert bad["flow_lines"] == ["❌ 3 database(s) checked, 1 unusable"]


def test_the_plain_files_and_the_retention_each_on_a_line():
    done = M.plain_step("R", PLAIN, target="DRILL-01", cleaned={
        "plain": {"plain_files": 48, "deleted": 48, "already_gone": 0, "bytes_deleted": 109_576_192},
        "pruned": {"pruned": 2, "retention_seconds": 86400}, "kept": 1})

    assert done["flow_title"] == "R · 10. Plain files cleared"
    assert done["flow_lines"] == ["✅ 48 of 48 plain file(s) deleted on DRILL-01 (104.5 MB), each held to its "
                                  "catalogued size and sha256, then read back gone",
                                  "- staged backups past retention: 2 removed, 1 kept - not in the catalog"]


def test_a_plain_file_left_in_the_clear_is_a_cross_and_its_reason():
    done = M.plain_step("R", PLAIN, target="T", cleaned={
        "pruned": {"pruned": 0, "error": "listed in part"},
        "plain": {"plain_files": 2, "deleted": 1, "already_gone": 0, "bytes_deleted": 100,
                  "error": "1 decrypted file(s) could not be deleted"}})

    assert done["flow_title"] == "R · 10. Plain files cleared - NOT all"
    assert done["flow_lines"][0].startswith("❌ 1 of 2 plain file(s) deleted on T (100 bytes), each held to its "
                                            "catalogued size and sha256, then read back gone - 1 decrypted")
    assert done["flow_lines"][1] == "❌ staged backups past retention: 0 removed - listed in part"


def test_the_end_says_what_went_in_what_the_check_found_and_where_it_stopped():
    done = M.process_done("R", status="done", last=DONE, failed_at=None, seconds=75,
                          warnings=["a piece was passed over"], restored={
        "restored": "APPDB: full F + 2 log(s)", "verified": "1 database(s) checked, 0 unusable",
        "landed": "APPDB: last backup applied ended 2026-11-12 09:00:05 (restored to the end of its chain)",
        "continued": "APPDB: continued after APPDB_LOG_07.trn", "plain_deleted": "48 of 48 decrypted file(s)"})

    assert done["flow_title"] == "R · 11. Restore process done with a warning"
    assert done["flow_lines"] == [
        "✅ restored: APPDB: full F + 2 log(s)", "✅ checked: 1 database(s) checked, 0 unusable",
        "✅ stopped: APPDB: last backup applied ended 2026-11-12 09:00:05 (restored to the end of its chain)",
        "↪ continued: APPDB: continued after APPDB_LOG_07.trn", "✅ plain files deleted: 48 of 48 decrypted file(s)",
        "⚠ a piece was passed over", "75 s"]


def test_a_failure_is_titled_failed_at_its_step_and_gives_the_reason():
    failed = M.process_done("R", status="error", last=DONE, failed_at=DIFF,
                            error="restore-diff failed: Msg 3201", seconds=9)

    assert failed == {"flow_title": "R · 11. Restore process FAILED at step 6",
                      "flow_lines": ["❌ restore-diff failed: Msg 3201", "9 s"]}
    copy_done = _row(3, "Copy only process done")
    assert M.process_done("R", status="error", copy_only=True, last=copy_done, failed_at=COPY)["flow_title"] == \
        "R · 3. Copy only process FAILED at step 2"


def test_a_refusal_before_its_rows_were_written_is_at_step_0():
    refused = M.process_done("R", status="error", last=None, failed_at=None, error="no kind matches")

    assert refused["flow_title"] == "R · Restore process FAILED at step 0"


def test_a_failure_names_the_plain_files_it_left_and_what_deletes_them():
    """2.2.0.8: a run that failed after its copy left the decrypted chain on the target - and said nothing of it."""
    failed = M.process_done("R", status="error", last=DONE, failed_at=FULL, error="Msg 3241", left={
        "files": 12, "bytes": 5 * 1024 ** 3, "target": "DRILL-01", "folders": ["/stage/R"], "restore_id": "R"})

    assert failed["flow_lines"][:2] == [
        "❌ Msg 3241", "⚠ 12 plain file(s) left on DRILL-01:/stage/R (5.0 GB) - the next run of R that works deletes them"]


def test_a_copy_only_run_says_nothing_was_restored():
    done = M.process_done("R", status="done", copy_only=True, last=_row(3, "Copy only process done"), failed_at=None)

    assert done["flow_title"] == "R · 3. Copy only process done"
    assert done["flow_lines"] == ["✅ the files are staged and proven on the target - nothing restored"]


def test_a_size_is_said_as_a_person_reads_it():
    assert [M.size_said(n) for n in (0, 512, 1024, 109_576_192, 5 * 1024 ** 3, None, "x")] == [
        "0 bytes", "512 bytes", "1.0 KB", "104.5 MB", "5.0 GB", "", ""]


def test_a_line_is_one_line_whatever_the_engine_wrote_in_it():
    fields = M.process_done("R", status="error", last=DONE, failed_at=FULL,
                            error="Msg 3201\n   cannot open\tbackup device")

    assert fields["flow_lines"] == ["❌ Msg 3201 cannot open backup device"]


# --------------------------------------------------------------------------- #
# ORD 531, item 10 (2.2, 1.654): each step named by its row, the time with its zone, after a step
# --------------------------------------------------------------------------- #
def test_a_chain_step_is_said_under_the_name_its_row_was_given():
    facts = {"database": "", "summary": "base backup F + 3 incremental(s)"}

    assert M.chain_step("R", _row(4, "Restore FULL_BASE + INCR_BASE + WAL"), 1, event="start", facts=facts)[
        "flow_title"] == "R · 4.1 Restore FULL_BASE + INCR_BASE + WAL started"


def test_each_log_is_one_message_numbered_under_its_step():
    said = M.log_step("R", LOG, 3, facts={"database": "APPDB", "files": ["APPDB_LOG_3.trn"]}, seconds=2)

    assert said["flow_title"] == "R · 7.3 Restore LOG APPDB_LOG_3.trn done"


def test_the_start_and_the_end_say_when_with_the_zone():
    """Run 21577's last message said only ``8416 s``."""
    zoned = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [+-]\d{2}")
    start = M.process_started("R", START, ROWS, source="S", target="T", moment="", started_at="2026-12-16T09:19:16Z")
    end = M.process_done("R", status="done", last=DONE, failed_at=None, seconds=8416,
                         started_at="2026-12-16T09:19:16Z", finished_at="2026-12-16T11:39:33Z")

    assert zoned.search(start["flow_lines"][0])
    assert zoned.search(end["flow_lines"][-1]) and "→" in end["flow_lines"][-1]
    assert end["flow_lines"][-1].endswith("· 8416 s")


def _say(monkeypatch, said):
    from dbabrain.backup_restore import workflow

    monkeypatch.setattr(workflow, "emit_backup_restore_event", lambda **k: said.append(k["metadata"]["flow_title"]))
    say = workflow._RestoreSay(app_config=None, logger=None, notify=None, metadata={}, restore_id="R", target="B")
    say.follow(ROWS)
    return say


def test_a_failure_after_a_step_said_done_is_after_it_not_in_it(monkeypatch):
    """Run 21577 deleted its 409 plain files in step 10, said so, and was then said *FAILED at step 10*."""
    said = []
    say = _say(monkeypatch, said)
    say.tell("RESTORE_PLAIN_FILES_CLEARED_DONE", M.plain_step("R", PLAIN, target="B", cleaned={
        "plain": {"plain_files": 1, "deleted": 1, "already_gone": 0, "bytes_deleted": 1}, "pruned": {}}), row=PLAIN)
    say.done(PLAIN)
    say.finished(status="error", error="the answer is not its declaration")

    assert said[-1] == "R · 11. Restore process FAILED after step 10"


def test_a_failure_inside_a_step_is_still_at_it_after_one_of_its_logs_said_done(monkeypatch):
    said = []
    say = _say(monkeypatch, said)
    say.entering(LOG)
    say.tell("RESTORE_LOG_DONE", M.log_step("R", LOG, 1, facts={"files": ["L1.trn"]}), row=LOG)
    say.finished(status="error", error="Msg 4305")

    assert said[-1] == "R · 11. Restore process FAILED at step 7"
