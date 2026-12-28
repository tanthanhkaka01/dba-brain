"""A stored backup file its server cannot read is damaged, said once, and a lost log is a broken chain (2026-12-18).

Why it matters: ACME-192-0-2-53 writes its backups to a USB disk with bad blocks. The LOG run of 12:41:35Z wrote
Damage_LOG_20261217_124138Z.trn onto one; the run ended ERROR and said nothing of the chain. After it every LOG run's
scrub failed WHOLE on that file's CRC error - 13 files "could not be re-read" - and sent that WARNING 46 times, into
the chat that carries the failures. Nobody was told that no moment after 12:41Z could be restored.

The operator's rule: a file its server opened and could not read is DAMAGED - marked in the catalog with the host's
words and the moment, nothing deleted, CRITICAL once, never read again - and for a log, WAL segment or archivelog
the message says the window it breaks, read by the engine's numbers only (2.5.0.4): from the end of the log it follows
to the next full or differential that needs nothing of it, or broken until one is taken. The very file of the case held
no change (its first and last LSN are the same), so its chain is whole without it - the alert of 2026-12-18 01:50Z said
BROKEN for eight hours the restore page rightly drew as covered; it now says the file is damaged and its chain whole. A failed log run that leaves its file unproven breaks the chain the same way. A server
the scrub cannot reach at all is still a warning.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from conftest import sequenced, step_row

from dbabrain.backup_restore import backup as backup_module
from dbabrain.backup_restore import backup_messages
from dbabrain.db.backup_catalog import CATALOG_SCHEMA_VERSION
from dbabrain.lib import integrity as I
from tests.backup_restore.test_every_backup_run_records_its_files_and_their_checksums import (  # noqa: F401
    SHA_A, SHA_B, _job, _line, _receipt, _result, _scheduled, catalog)

CRC = 'Exception calling "ComputeHash" with "1" argument(s): "Data error (cyclic redundancy check)."'


#: Each file's place in the log (2.5.0.4): the window a lost log breaks is read by these, never by when it was taken.
LSN = {"Damage_FULL_1.bak": (100, 200), "Damage_LOG_1.trn": (150, 300), "Damage_LOG_2.trn": (300, 400),
       "Damage_FULL_2.bak": (500, 600)}


def _chain(first, last, checkpoint=None):
    """A receipt's declared ``chain`` (``output_receipt_chain``)."""
    return {"chain_first": str(first), "chain_last": str(last), "chain_checkpoint": str(checkpoint or first),
            "chain_base": None, "chain_diff_base": None, "chain_timeline": None}


def _placed(file_type, sha, path):
    """A receipt line with its LSNs (:data:`LSN`)."""
    return _line("Damage", file_type, path, sha=sha, size=1, host_path=path, container="m",
                 chain=_chain(*LSN[path.rsplit("/", 1)[-1]]))


def _row(kind, name, first, last, began, ended=None, **extra):
    """A catalog row as ``position_rows`` answers it, sound unless ``extra`` says otherwise."""
    return {"file_type": kind, "database_name": "Damage", "file_name": name, "verdict": "ok", "state": "present",
            "backup_started_at": began, "backup_ended_at": ended or began, "chain_first": first, "chain_last": last,
            "chain_checkpoint": first, **extra}


def _record(catalog, job, lines, *, run, started, ended):
    backup_module.record_in_catalog(catalog, job, _result(job, lines), job_run_id=run,
                                    started_at=started, finished_at=ended)


def _scrub_world(monkeypatch, catalog, job, answer):
    """verify_backup_files against ``catalog`` with ``answer(request) -> file-checksum's data``."""
    asked: list[dict] = []

    def file_checksum(command, request, **_kw):
        asked.append(request)
        return answer(request)

    target = SimpleNamespace(host="192.0.2.53", port=22, username="u", key_file="", password_ref="",
                             platform="linux", access="ssh", ssl=False)
    monkeypatch.setattr(backup_module, "BackupCatalogStore", SimpleNamespace(from_config=lambda c: catalog))
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: target)
    monkeypatch.setattr(backup_module.common_cli, "run", file_checksum)
    monkeypatch.setattr(backup_module, "utc_now_text", lambda: "2026-12-18T00:30:00Z")
    return asked


def _incident(catalog, *, later_full: bool):
    """The entry as the catalog held it: a FULL, two LOGs, the second on the bad block - and, with
    ``later_full``, the FULL of the next night."""
    full, log = _job(backup_id="DAMAGE", job="full"), _job(backup_id="DAMAGE", job="log")
    _record(catalog, full, [_placed("FULL", SHA_A, "/b/Damage_FULL_1.bak")],
            run=1, started="2026-12-17T01:00:00Z", ended="2026-12-17T01:10:00Z")
    _record(catalog, log, [_placed("LOG", SHA_A, "/b/Damage_LOG_1.trn")],
            run=2, started="2026-12-17T12:26:35Z", ended="2026-12-17T12:26:40Z")
    _record(catalog, log, [_placed("LOG", SHA_B, "/b/Damage_LOG_2.trn")],
            run=3, started="2026-12-17T12:41:35Z", ended="2026-12-17T12:41:40Z")
    if later_full:
        _record(catalog, full, [_placed("FULL", SHA_B, "/b/Damage_FULL_2.bak")],
                run=4, started="2026-12-18T01:00:00Z", ended="2026-12-18T01:10:00Z")
    return log


def _damaged_answer(request):
    files = [{"path": path, "sha256": SHA_B if path.endswith(("_2.bak",)) else SHA_A, "size_bytes": 1,
              "mtime_utc": "2026-12-17T12:00:00Z"}
             for path in request["paths"] if not path.endswith("Damage_LOG_2.trn")]
    unreadable = [{"path": path, "sha256": None, "size_bytes": 1, "mtime_utc": "2026-12-17T12:41:40Z",
                   "reason": CRC} for path in request["paths"] if path.endswith("Damage_LOG_2.trn")]
    return {"files": files, "missing": [], "unreadable": unreadable}


# --------------------------------------------------------------------------- the scrub
def test_a_file_its_server_could_not_read_is_marked_damaged_and_the_others_are_still_checked(monkeypatch, catalog):
    log = _incident(catalog, later_full=False)
    _scrub_world(monkeypatch, catalog, log, _damaged_answer)

    summary = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    assert summary["unreadable"] == [], "its server answered: this is not a server that could not be reached"
    assert summary["checked"] == 2 and summary["match"] == 2
    [bad] = summary["damaged"]
    assert bad["file"] == {"server_id": "ACME-192-0-2-250", "file": "Damage_LOG_2.trn",
                           "host_path": "/b/Damage_LOG_2.trn"}
    assert (bad["database_name"], bad["file_type"], bad["reason"]) == ("Damage", "LOG", CRC)
    assert bad["found_at"] == "2026-12-18T00:30:00Z" and bad["repository_copy"] is False
    rows = {row["file_name"]: row for row in catalog.backup_history(server_id="ACME-192-0-2-250")}
    assert rows["Damage_LOG_2.trn"]["state"] == "damaged"
    assert rows["Damage_LOG_2.trn"]["damaged_why"] == CRC
    assert str(rows["Damage_LOG_2.trn"]["damaged_at"]).startswith("2026-12-18")
    assert rows["Damage_LOG_1.trn"]["state"] == "present", "nothing else is touched, nothing is deleted"


def test_a_lost_log_says_no_moment_can_be_restored_until_the_next_full(monkeypatch, catalog):
    log = _incident(catalog, later_full=True)
    _scrub_world(monkeypatch, catalog, log, _damaged_answer)

    [bad] = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")["damaged"]

    assert bad["chain_gap"] == {"database_name": "Damage", "file": "Damage_LOG_2.trn", "file_type": "LOG", "placed": True,
                                "lost_from": "2026-12-17T12:26:40Z", "next_base": "Damage_FULL_2.bak",
                                "next_base_started_at": "2026-12-18T01:00:00Z"}
    said = I.chain_gap_said(bad["chain_gap"])
    assert "BROKEN at Damage_LOG_2.trn" in said
    assert "from 2026-12-17T12:26:40Z to 2026-12-18T01:00:00Z can be restored" in said, "from the log it follows"
    assert bad["chain_whole"] == ""


def test_with_no_full_since_the_chain_stays_broken_until_one_is_taken(monkeypatch, catalog):
    log = _incident(catalog, later_full=False)
    _scrub_world(monkeypatch, catalog, log, _damaged_answer)

    [bad] = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")["damaged"]

    assert bad["chain_gap"]["next_base"] is None and bad["chain_gap"]["next_base_started_at"] is None
    assert "stays broken until a full or differential of Damage is taken" in I.chain_gap_said(bad["chain_gap"])


def test_a_damaged_file_is_never_read_again_and_never_said_again(monkeypatch, catalog):
    log = _incident(catalog, later_full=False)
    asked = _scrub_world(monkeypatch, catalog, log, _damaged_answer)
    backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    again = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    assert again["damaged"] == []
    assert not any(path.endswith("Damage_LOG_2.trn") for path in asked[-1]["paths"])
    assert [row["file_name"] for row in catalog.files_to_check(backup_id="DAMAGE")].count("Damage_LOG_2.trn") == 0


def test_a_damaged_file_stays_on_the_block_it_lies_on_whatever_its_age(monkeypatch, catalog):
    """The very file is kept on purpose: it holds the bad block, and nothing else is written there. It has this tool's own name and is past
    any window one day, so each of the three that remove a backup by themselves is held to it: the release after a copy, the prune, the
    script's age cut (``test_a_backup_on_the_repository_is_not_cut_by_age_at_its_source``: it stops at ``offload_files_since``)."""
    from dbabrain.backup_restore import prune

    log = _incident(catalog, later_full=True)
    _scrub_world(monkeypatch, catalog, log, _damaged_answer)
    assert "Damage_LOG_2.trn" in [row["file_name"] for row in catalog.files_to_offload(backup_id="DAMAGE")], "sound, it would be copied and released"
    backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")

    assert "Damage_LOG_2.trn" not in [row["file_name"] for row in catalog.files_to_offload(backup_id="DAMAGE")]
    assert "Damage_LOG_2.trn" not in [row["file_name"] for row in catalog.files_to_release(backup_id="DAMAGE")]
    [row] = [row for row in catalog.backup_history(server_id="ACME-192-0-2-250") if row["file_name"] == "Damage_LOG_2.trn"]
    held = prune.not_on_the_repository(SimpleNamespace(enabled=True, files_since="2026-12-09T07:30:00Z"), {"/b/Damage_LOG_2.trn": row})
    assert "no verified copy on the repository yet" in held["/b/Damage_LOG_2.trn"]


def test_a_damaged_full_breaks_no_chain_and_a_log_with_a_proven_repository_copy_is_carried_by_it():
    full = {"file_type": "FULL", "database_name": "Damage", "file_name": "F.bak"}
    copied = {"file_type": "LOG", "database_name": "Damage", "file_name": "L.trn", "offload_state": "verified"}

    assert I.chain_gap(full, []) is None
    assert I.chain_gap(copied, []) is None


LOST = _row("LOG", "L.trn", 300, 400, "2026-12-17T12:41:35Z", verdict="hash_failed")


def test_a_full_that_is_itself_unproven_does_not_mend_the_chain():
    rows = [_row("FULL", "bad.bak", 500, 510, "2026-12-18T01:00:00Z", verdict="hash_failed"),
            _row("FULL", "other.bak", 500, 510, "2026-12-18T01:00:00Z", database_name="Other"),
            _row("DIFF", "d.bak", 600, 610, "2026-12-18T06:00:00Z")]

    assert I.chain_gap(LOST, rows)["next_base"] == "d.bak"


def test_a_log_that_held_no_change_breaks_nothing():
    """The file of the case, as msdb holds it: first LSN = last LSN, the log after it begins at the same one."""
    at = 2709000002757500001
    lost = _row("LOG", "Damage_LOG_20261217_124138Z.trn", at, at, "2026-12-17T12:41:38Z", verdict="hash_failed",
                state="damaged")
    rows = [_row("DIFF", "d1.bak", 2709000002757300001, at, "2026-12-16T20:03:38Z"), lost,
            _row("LOG", "l2.trn", at, at, "2026-12-17T12:48:29Z"),
            _row("DIFF", "d2.bak", at, 2709000002757700001, "2026-12-17T20:28:54Z")]

    assert I.chain_gap(lost, rows) is None
    assert I.chain_whole_said(lost, rows) == (
        f"it held no change of Damage (its first and last LSN are both {at}): the LOG chain is whole without it")


def test_a_log_whose_changes_another_log_carries_breaks_nothing():
    rows = [LOST, _row("LOG", "wide.trn", 300, 450, "2026-12-17T12:56:00Z")]

    assert I.chain_gap(LOST, rows) is None
    assert "every change it held is in other LOG backups" in I.chain_whole_said(LOST, rows)
    assert I.chain_gap(LOST, [LOST, _row("LOG", "part.trn", 300, 350, "2026-12-17T12:56:00Z")]) is not None, "a part is not all"


def test_the_next_base_is_the_first_past_the_files_end_by_lsn_never_by_the_time_it_began():
    """A differential begun after the lost log but ending inside its range still needs it; one past its end does not."""
    rows = [_row("LOG", "before.trn", 200, 300, "2026-12-17T12:26:35Z", "2026-12-17T12:26:40Z"),
            _row("DIFF", "inside.bak", 340, 350, "2026-12-17T13:00:00Z"),
            _row("DIFF", "past.bak", 390, 400, "2026-12-17T20:28:54Z")]

    gap = I.chain_gap(LOST, rows)

    assert (gap["lost_from"], gap["next_base"]) == ("2026-12-17T12:26:40Z", "past.bak")
    assert I.chain_gap(LOST, rows[:2])["next_base"] is None


def test_a_lost_log_with_no_lsn_is_not_placed_by_its_time_and_says_so():
    lost = _row("LOG", "L.trn", None, None, "2026-12-17T12:41:35Z")
    gap = I.chain_gap(lost, [_row("FULL", "f.bak", 500, 600, "2026-12-18T01:00:00Z")])

    assert gap["placed"] is False and gap["next_base"] is None
    said = I.chain_gap_said(gap)
    assert said.startswith("L.trn has no LSN in the catalog") and "catalog-chain-coordinates" in said
    assert "BROKEN" not in said and I.chain_whole_said(lost, []) == ""


def test_a_wal_segment_and_an_archivelog_are_read_by_their_own_numbers():
    for kind, base, word in (("WAL", "FULL_BASE", "WAL position"), ("ARCHIVELOG", "RMAN_L0", "SCN")):
        lost = _row(kind, "lost", 300, 400, "2026-12-17T12:41:35Z")
        rows = [_row(kind, "before", 200, 300, "2026-12-17T12:26:35Z"),
                _row(base, "short", 350, 360, "2026-12-17T13:00:00Z"), _row(base, "next", 400, 500, "2026-12-18T01:00:00Z")]
        sequenced([lost, *rows])

        assert I.chain_gap(lost, rows)["next_base"] == "next"
        assert I.chain_gap(lost, rows)["lost_from"] == "2026-12-17T12:26:35Z"
        assert word in I.chain_gap_said(I.chain_gap({**lost, "chain_last": None}, rows))


def test_the_scrub_says_a_damaged_log_that_held_no_change_leaves_its_chain_whole(monkeypatch, catalog):
    monkeypatch.setitem(LSN, "Damage_LOG_2.trn", (300, 300))
    log = _incident(catalog, later_full=True)
    _scrub_world(monkeypatch, catalog, log, _damaged_answer)

    [bad] = backup_module.verify_backup_files(app_config=SimpleNamespace(), config_path="x")["damaged"]

    assert bad["chain_gap"] is None and "the LOG chain is whole without it" in bad["chain_whole"]
    lines = backup_messages.backup_done(
        _job(), step_row("backup_done", 3, "Backup on S done"), result=SimpleNamespace(status="done", error_text=None, stdout=""),
        scrub={"checked": 2, "match": 2, "damaged": [bad]}, started_at="2026-12-18T00:30:00Z",
        finished_at="2026-12-18T00:31:00Z", catalog_summary=None, anomalies=[], markers=[], server_metadata=None)["flow_lines"]
    assert any(line.startswith("❌ DAMAGED: Damage_LOG_2.trn") for line in lines), "the file is lost all the same"
    assert any(line.startswith("✅ it held no change of Damage") for line in lines) and not any("BROKEN" in x for x in lines)


# --------------------------------------------------------------------------- the run
def test_a_damaged_stored_file_makes_the_run_critical_and_names_the_file_and_the_chain(monkeypatch, catalog):
    gap = {"database_name": "Damage", "file": "Damage_LOG_2.trn", "file_type": "LOG", "placed": True,
           "lost_from": "2026-12-17T12:41:35Z", "next_base": None, "next_base_started_at": None}
    monkeypatch.setattr(backup_module, "verify_backup_files", lambda **k: {
        "checked": 12, "match": 12, "mismatch": [], "missing": [], "unreadable": [],
        "damaged": [{"file": {"server_id": "ACME-192-0-2-53", "file": "Damage_LOG_2.trn", "host_path": "F:/x"},
                     "database_name": "Damage", "file_type": "LOG", "reason": CRC,
                     "found_at": "2026-12-18T00:30:00Z", "repository_copy": False, "chain_gap": gap,
                          "chain_whole": ""}]})

    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak")])

    assert row["status"] == "DONE", "tonight's backup stands"
    assert row["level"] == "critical"
    assert "DAMAGED stored backup Damage_LOG_2.trn (Damage, LOG) on ACME-192-0-2-53" in row["message"]
    assert "cyclic redundancy check" in row["message"]
    assert "the LOG chain of Damage is BROKEN at Damage_LOG_2.trn" in row["message"]
    assert row["metadata"]["scrub"]["damaged_count"] == 1


def test_a_server_the_scrub_cannot_reach_is_still_a_warning(monkeypatch, catalog):
    monkeypatch.setattr(backup_module, "verify_backup_files", lambda **k: {
        "checked": 0, "match": 0, "mismatch": [], "missing": [], "damaged": [],
        "unreadable": [{"file": "a.bak", "why": "ACME: connection refused"}]})

    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak")])

    assert row["level"] == "warning" and "DAMAGED" not in row["message"]
    assert row["metadata"]["scrub"]["damaged_count"] == 0


def test_a_failed_log_run_that_left_its_file_unproven_says_the_chain_it_breaks(monkeypatch, catalog):
    """The 12:41Z run itself: its file written, its hash not taken - ERROR, and now CRITICAL with the window."""
    log = _job(backup_id="DAMAGE", job="log")

    row = _scheduled(monkeypatch, catalog, log, [_placed("LOG", "", "/b/Damage_LOG_2.trn")])

    assert row["status"] == "ERROR" and row["level"] == "critical"
    assert "the LOG chain of Damage is BROKEN at Damage_LOG_2.trn" in row["message"]
    [gap] = row["metadata"]["chain_broken"]
    assert gap["file"] == "Damage_LOG_2.trn" and gap["next_base"] is None


def test_a_failed_full_run_breaks_no_chain(monkeypatch, catalog):
    row = _scheduled(monkeypatch, catalog, _job(), [_line("A", "FULL", "/b/a.bak", sha="")])

    assert row["status"] == "ERROR" and "chain_broken" not in row["metadata"]
    assert "BROKEN" not in row["message"]


# --------------------------------------------------------------------------- what it says, and where it is kept
def test_the_step_message_gives_each_damaged_file_and_each_broken_chain_a_line_of_its_own():
    gap = {"database_name": "Damage", "file": "Damage_LOG_2.trn", "file_type": "LOG", "placed": True,
           "lost_from": "2026-12-17T12:41:35Z", "next_base": None, "next_base_started_at": None}
    scrub = {"checked": 12, "match": 12, "mismatch": [], "missing": [], "unreadable": [],
             "damaged": [{"file": {"server_id": "S", "file": "Damage_LOG_2.trn", "host_path": "F:/x"},
                          "database_name": "Damage", "file_type": "LOG", "reason": CRC,
                          "found_at": "2026-12-18T00:30:00Z", "repository_copy": False, "chain_gap": gap,
                          "chain_whole": ""}]}
    done = SimpleNamespace(status="done", error_text=None, stdout="")
    failed = SimpleNamespace(status="error", error_text="exited 0 without printing result", stdout="")
    common = {"started_at": "2026-12-18T00:30:00Z", "finished_at": "2026-12-18T00:31:00Z", "catalog_summary": None,
              "anomalies": [], "markers": [], "server_metadata": None}

    lines = backup_messages.backup_done(_job(), step_row("backup_done", 3, "Backup on S done"), result=done, scrub=scrub, **common)["flow_lines"]
    failed_lines = backup_messages.backup_done(_job(job="log"), step_row("backup_done", 3, "Backup on S done"), result=failed, scrub=None, chain_broken=[gap],
                                               **common)["flow_lines"]

    assert any(line.startswith("❌ DAMAGED: Damage_LOG_2.trn (Damage, LOG) on S") for line in lines), lines
    assert any(line.startswith("❌ the LOG chain of Damage is BROKEN at Damage_LOG_2.trn") for line in lines), lines
    assert any(line.startswith("❌ the LOG chain of Damage is BROKEN") for line in failed_lines), failed_lines


def test_the_catalog_keeps_the_damage_with_its_reason_and_its_moment(catalog):
    assert CATALOG_SCHEMA_VERSION >= 20 and "damaged" in I.BACKUP_FILE_STATES
    job = _job(backup_id="DAMAGE", job="log")
    _record(catalog, job, [_receipt("Damage", "LOG", SHA_A, "/b/l.trn", "/b/l.trn")],
            run=1, started="2026-12-17T12:41:35Z", ended="2026-12-17T12:41:40Z")
    [row] = catalog.files_to_check(backup_id="DAMAGE")

    catalog.mark_damaged(int(row["file_id"]), why=CRC, at="2026-12-18T00:30:00Z")

    [held] = catalog.backup_history(server_id="ACME-192-0-2-250")
    assert (held["state"], held["damaged_why"]) == ("damaged", CRC)
    assert catalog.files_to_check(backup_id="DAMAGE") == []


@pytest.mark.parametrize("found, code", [
    ({}, 0), ({"damaged": [{"file": "a.trn"}]}, 1), ({"mismatch": [{"file": "a.trn"}]}, 1),
    ({"missing": [{"file": "a.trn"}]}, 1), ({"unreadable": [{"file": "a.trn", "why": "no answer"}]}, 0)])
def test_verify_backup_files_exits_1_for_a_damaged_file_as_for_a_changed_one(monkeypatch, tmp_path, found, code):
    """It exited 0 with damaged files in its answer, so whoever read the exit code alone was told all was well
    (2.7.0.83). A server that did not answer says nothing about its files: that stays 0, and in the answer."""
    from dbabrain.backup_restore import cli

    summary = {"checked": 1, "match": 0, "mismatch": [], "missing": [], "skipped": [], "pruned": [], "unreadable": [],
               "unhashed": [], "hashed_late": [], "discarded": [], "damaged": [], **found}
    monkeypatch.setattr(backup_module, "verify_backup_files", lambda **_kwargs: summary)
    monkeypatch.setattr(cli, "patch_stdout", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "load_config", lambda *_a, **_k: SimpleNamespace(log_dir=tmp_path))

    assert cli.main(["verify-backup-files", "--config", str(tmp_path / "config.json")]) == code
