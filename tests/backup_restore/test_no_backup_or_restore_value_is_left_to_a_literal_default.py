"""The backup and restore code reads no configuration value through a literal default (1.518 phase 4,
the operator 2026-12-09: *the code defaults nothing, no fallback, everything config, no hard code*).

A ``.get("field") or <literal>`` or ``.get("field", <literal>)`` on a record is a second answer to what
the record states - the one a run took when the record said nothing, written where no reader of the
configuration looks. Phases 1-4 of 1.518 moved each such value into the stated table
(``lib.restore.stated``) or the request that carries it. What remains below is read off an answer, a
row or a message - a count, a status, a wording - or is debt, named with what it waits for. A new site
fails here: state the value on its record instead, or add it to the list with why it is not
configuration. A listed site that is gone fails too, so the list stays the truth.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "dbabrain"
PACKAGES = ("backup_restore", "lib/restore", "common/restorestep", "common/backup", "common/backupfiles")
_LITERAL = r"""(-?\d[\d_.*]*|"[^"]+"|'[^']+')"""
_SITE = re.compile(r'\.get\(\s*"([A-Za-z_]+)"\s*(?:\)\s*or\s*' + _LITERAL + r'|,\s*' + _LITERAL + r'\s*\))')

#: Zero, read off an answer or a row: a count, a size, an exit code, an LSN the header did not carry.
ANSWER_COUNTS = {
    ("backup_restore/backup.py", "checked"),
    ("backup_restore/backup.py", "files"),
    ("backup_restore/backup.py", "match"),
    ("backup_restore/backup.py", "not_a_backup"),
    ("backup_restore/backup_messages.py", "files"),
    ("backup_restore/certificate.py", "exit_code"),
    ("backup_restore/cli.py", "databases_considered"),
    ("backup_restore/cli.py", "duration_seconds"),
    ("backup_restore/cli.py", "failed"),
    ("backup_restore/cli.py", "skipped"),
    ("backup_restore/cli.py", "success"),
    ("backup_restore/copy_backup.py", "match"),
    ("backup_restore/copy_gate.py", "recopied"),
    ("backup_restore/delete_backup.py", "size_bytes"),
    ("backup_restore/offload.py", "match"),
    ("backup_restore/preflight.py", "exit_code"),
    ("backup_restore/repository_encryption.py", "encrypted_files"),
    ("backup_restore/repository_encryption.py", "size_bytes"),
    ("backup_restore/restore_messages.py", "already_gone"),
    ("backup_restore/restore_messages.py", "deleted"),
    ("backup_restore/restore_messages.py", "kept"),
    ("backup_restore/restore_messages.py", "plain_files"),
    ("backup_restore/restore_script.py", "bytes_copied"),
    ("backup_restore/restore_script.py", "copied"),
    ("backup_restore/restore_script.py", "match"),
    ("backup_restore/restore_script.py", "pruned"),
    ("backup_restore/restore_script.py", "retention_seconds"),
    ("backup_restore/restore_script.py", "size_bytes"),
    ("backup_restore/restore_script.py", "skipped"),
    ("backup_restore/schedule.py", "files"),
    ("backup_restore/workflow.py", "checked"),
    ("backup_restore/workflow.py", "copied"),
    ("backup_restore/workflow.py", "deleted"),
    ("backup_restore/workflow.py", "encrypted"),
    ("backup_restore/workflow.py", "failed"),
    ("backup_restore/workflow.py", "files_considered"),
    ("backup_restore/workflow.py", "rows"),
    ("backup_restore/workflow.py", "size_bytes"),
    ("backup_restore/workflow.py", "skipped"),
    ("common/backupfiles/sqlserver.py", "size"),
}
#: ``"?"`` in an error message naming a record that names nothing.
MESSAGE_LABELS = {
    ("backup_restore/cli.py", "target_id"),
    ("backup_restore/config.py", "restore_id"),
    ("backup_restore/config.py", "source_id"),
    ("lib/restore/stated.py", "backup_id"),
}
#: Every other literal, with why it is not a configuration value - or the debt it is.
OTHER = {
    ('backup_restore/backup.py', 'status', 'error'):
        "an answer's status, read off a command that gave none",
    ('backup_restore/cli.py', 'BACKUP_LEVEL', 'unset (script default: diff/incr)'):
        "a listing's wording for a job that states no level",
    ('backup_restore/cli.py', 'action', 'restore'):
        "a run row's metadata, read for a message",
    ('backup_restore/cli.py', 'column', 'file_type'):
        "a CLI request's own option (which column a report groups by)",
    ('backup_restore/cli.py', 'restore_id', ','):
        "a message's separator",
    ('backup_restore/cli.py', 'restore_mode', 'LATEST'):
        "a restore's answer, read for its summary",
    ('backup_restore/cli.py', 'status', 'UNKNOWN'):
        "a restore's answer, read for its summary",
    ('backup_restore/events.py', 'restore_mode', 'LATEST'):
        "a run's metadata, read for its event",
    ('backup_restore/instance_bundle_store.py', 'type', 'file'):
        "a bundle manifest's item kind (the manifest's own format)",
    ('backup_restore/offload.py', 'error', 'not copied'):
        "an answer's wording when copy-files gave no error",
    ('backup_restore/restore_by_id.py', 'moment', 'the newest backup'):
        "a message's wording",
    ('backup_restore/restore_by_id.py', 'op', 'a step'):
        "a message's wording",
    ('backup_restore/restore_database.py', 'certificate_name', 'unknown'):
        "an answer's wording",
    ('backup_restore/restore_messages.py', 'op', 'a step'):
        "a message's wording",
    ('backup_restore/restore_script.py', 'error', 'copy-files gave no answer for it'):
        "an answer's wording",
    ('backup_restore/restore_script.py', 'method', 'ssh'):
        "a login block this module built itself (WinRM or SSH)",
    ('backup_restore/restore_script.py', 'reason', 'not under the staging'):
        "an answer's wording",
    ('backup_restore/source_clock.py', 'rman_chain_json', '{}'):
        "a run row's stored JSON, empty when none was recorded",
    ('common/restorestep/sqlserver.py', 'stats', 10):
        "RESTORE's progress interval (STATS = percent), not a choice of the entry",
}


def _sites() -> Counter:
    found: Counter = Counter()
    for package in PACKAGES:
        for path in sorted((ROOT / package).rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            for match in _SITE.finditer(path.read_text(encoding="utf-8")):
                value = match.group(2) or match.group(3)
                found[(relative, match.group(1), value)] += 1
    return found


def _allowed(site: tuple[str, str, str]) -> bool:
    relative, field, value = site
    if value == "0":
        return (relative, field) in ANSWER_COUNTS
    if value == '"?"':
        return (relative, field) in MESSAGE_LABELS
    return (relative, field, _literal(value)) in OTHER


def _literal(text: str):
    if text[0] in "\"'":
        return text[1:-1]
    return int(text) if text.lstrip("-").isdigit() else text


def test_no_backup_or_restore_value_is_read_through_a_new_literal_default():
    new = sorted(site for site in _sites() if not _allowed(site))
    assert not new, ("a literal default in the backup / restore code - state the value on its record "
                     f"(lib.restore.stated) or list it here with why it is not configuration: {new}")


def test_every_listed_site_is_still_there():
    found = {(relative, field) for relative, field, _value in _sites()}
    listed = ANSWER_COUNTS | MESSAGE_LABELS | {(relative, field) for relative, field, _value in OTHER}
    assert not sorted(listed - found), "a listed site is gone - take it off the list"
