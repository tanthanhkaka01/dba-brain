"""A share-driven restore says each step in the flow format, and each file as it goes in (0.39.0, 1.370).

The operator, 2026-11-13: *restore is like backup - it must message every step of its flow the same
way; restore has restore full -> diff -> log as well, a message for each* - and 2026-11-14: *one
message for each log file*. The restore from the repository got its flow messages that day; the
share-driven SQL Server path (full, diff and each log applied by ``sqlcmd`` from a share) still sent
the older shape - a fixed header and ``key=value`` lines - and said nothing between the copy and the
check, however many files went in.

Now its copy, its restore, each file, the check and the clean-up carry ``flow_title`` /
``flow_lines`` (``restore_messages``), and each file of each database is a message of its own as it
goes in: applied, passed over (a log SQL Server refused that the restore did not need, with the
reason), or failed. A step's start that is not a message of its own stays off Telegram.
"""

from __future__ import annotations




from dbabrain.backup_restore import restore_messages

# The rows of an SQL Server restore's list these messages are said under, as step 0 named them (2.5.0, 2.2.0.5).
LOG = {"number": 7, "name": "Restore LOG", "step": "restore_log"}
PLAIN = {"number": 10, "name": "Plain files cleared", "step": "restore_plain_files_cleared"}

TOO_EARLY = ("Msg 4326, Level 16, State 1. The log in this backup set terminates at LSN 90, "
             "which is too early to apply to the database.")


def test_a_file_is_said_with_its_number_its_result_and_why_it_was_passed_over():
    """Step 7 of the eleven (1.375): each log its own message, numbered under the step, and a file passed
    over said so with why."""
    facts = {"database": "APP", "landing": "APP", "files": ["l1.trn"], "log_number": 1, "log_total": 2}
    done = restore_messages.log_step("NIGHTLY", LOG, 1, facts=facts, seconds=2)
    passed = restore_messages.log_step("NIGHTLY", LOG, 2, facts={**facts, "files": ["l0.trn"], "log_number": 2},
                                       event="skipped", reason="Msg 4326: ends early")

    assert done == {"flow_title": "NIGHTLY · 7.1 Restore LOG l1.trn done",
                    "flow_lines": ["✅ APP: l1.trn - left restoring for the next step (1 of 2 logs) · 2 s"]}
    assert passed["flow_title"] == "NIGHTLY · 7.2 Restore LOG l0.trn skipped"
    assert passed["flow_lines"] == ["↷ APP: l0.trn - left restoring for the next step (2 of 2 logs)",
                                    "- Msg 4326: ends early"]


def test_the_cleanup_says_what_it_looked_at_and_removed():
    said = restore_messages.plain_step("NIGHTLY", PLAIN, target="TGT", cleaned={
        "plain": None, "pruned": {"ran": True, "pruned": 3, "retention_seconds": 86400}, "kept": 0})
    assert said["flow_title"] == "NIGHTLY · 10. Plain files cleared"
    assert said["flow_lines"] == ["- nothing was decrypted or staged plain for this restore",
                                  "- staged backups past retention: 3 removed"]


def test_a_cleanup_that_did_not_run_says_why_from_its_reason():
    # 2.2, 1.617: why it did not run is its reason; "skipped" held the sentence where other answers hold a count.
    said = restore_messages.plain_step("NIGHTLY", PLAIN, target="TGT", cleaned={
        "plain": None, "pruned": {"ran": False, "reason": "retention disabled", "pruned": 0,
                                  "retention_seconds": 0}, "kept": 0})
    assert said["flow_lines"][-1] == "- staged backups past retention: 0 removed (not run: retention disabled)"

