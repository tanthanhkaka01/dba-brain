"""Every backup and restore answer is its declared object, the items of its arrays included (2.2, 1.616).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - every function, every step.* The
audit of that day found answers whose arrays held objects nobody described (a backup's files, a copy's files, a
verify's databases), and fields declared as one type and produced as another: a receipt declared an object and
answered a boolean, `staged_into_container` declared a boolean and answered a list, a dry run's `scripts`
declared an array and answered a map, a PostgreSQL `port` answered as text.

So an array now names what its items are (`item_object`, `item_kind`) and the check walks them; each answer
below is built by the code that builds it in a run, and held to its declaration. Since 2.2 (1.636, plan
`audits/20261216_plan_pydantic_models_in_out.md` P3) every step function carries `@declared(answers=...)`
(`lib.declared`): its answer is validated by the strict model in the product, every run - and so in any test that
makes a step answer. The session-wide wrapping of `tests/conftest.py` that did it for the tests alone is gone.
"""

from __future__ import annotations

import pytest

from conftest import receipt_file

from dbabrain.lib import integrity, shared_objects

REFERENCE = shared_objects.load()


def _problems(name, record):
    return shared_objects.check_record(name, record, where="test", in_config=False, reference=REFERENCE)


# --------------------------------------------------------------------------- #
# The check walks the items of an array
# --------------------------------------------------------------------------- #
def test_an_item_that_is_not_its_declared_object_is_a_finding():
    answer = {"databases": [{"database_name": "APP", "ok": True, "state": "ONLINE", "detail": "", "colour": "red"}]}

    problems = _problems("output_verify_restore", answer)

    assert [p["field"] for p in problems] == ["colour"], problems


def test_an_item_of_another_json_type_is_a_finding():
    assert _problems("output_restore_step", {"staged_into_container": ["/stage", 3]})
    assert _problems("output_restore_step", {"staged_into_container": True}), "a boolean is no list"
    assert not _problems("output_restore_step", {"staged_into_container": ["/stage"]})


def test_a_string_where_an_item_object_is_declared_is_a_finding():
    problems = _problems("output_restore_step", {"steps": ["nomount", "duplicate"]})

    assert problems and "output_restore_step_run" in problems[0]["detail"]


# --------------------------------------------------------------------------- #
# Each answer as its code builds it
# --------------------------------------------------------------------------- #
def test_a_backup_files_line_is_its_declared_object():
    line = receipt_file("APP", "FULL", "/b/APP_FULL.bak", size=10, encrypted=True, start="2026-12-15T01:00:00Z",
                        chain={"chain_first": "100", "chain_last": "200", "chain_checkpoint": "150",
                               "chain_base": None, "chain_diff_base": None, "chain_timeline": None})
    [item] = integrity.parse_file_lines(line)

    assert item["encrypted"] is True, "a boolean, as the catalog's column is - it was 1"
    assert item["chain_first"] == "100" and item["chain_checkpoint"] == "150"
    assert not _problems("output_backup_file", item)


def test_a_receipt_is_a_boolean():
    assert not _problems("output_backup_database", {"receipt": True})
    assert _problems("output_backup_database", {"receipt": {"ok": True}})


def test_an_oracle_dry_run_names_its_steps_as_objects():
    from dbabrain.common.restorestep import restore_step

    answer = restore_step("full", {"db_type": "oracle", "dry_run": True, "backup_path": "/b/a.bkp",
                                   "backup_location": "/b", "oracle_sid": "FREE", "mode": "duplicate",
                                   "host": {"runtime": "docker", "host": "h", "container": "c"}})

    assert answer["steps"] == [{"step": "nomount"}, {"step": "duplicate"}]
    assert isinstance(answer["scripts"], dict)
    assert not _problems("output_restore_step", answer)


def test_a_listed_backup_is_its_declared_object():
    from dbabrain.common import backupfiles

    row = backupfiles.row(path="/b/APP_FULL.bak", kind="full", database="APP", size=10,
                          finished_at="2026-12-15 01:00:00", age=60, first_lsn="100", last_lsn="200")

    assert not _problems("output_backup_file_listing", row)


@pytest.mark.parametrize("name, item", [
    ("output_backup_stop_session", {"session_id": 57, "database": "Sales DB"}),
    ("output_hashed_file", {"path": "/b/a.bak", "sha256": "a" * 64, "size_bytes": 10, "mtime_utc": None}),
    ("output_listed_file", {"path": "/b/a.bak", "type": "file", "size_bytes": 10,
                            "mtime_utc": "2026-12-15T01:00:00Z"}),
    ("output_copied_file", {"source": "/a", "target": "/b", "file_name": "a", "size_bytes": 1, "sha256": "x",
                            "ok": True, "bytes_copied": 1, "sha256_streamed": "x", "error": ""}),
])
def test_each_item_object_takes_what_its_producer_builds(name, item):
    assert not _problems(name, item)


def test_a_session_id_given_as_text_is_a_finding():
    assert _problems("output_backup_stop_session", {"session_id": "57", "database": ""})


def test_an_answer_holds_json_types_where_a_request_may_be_typed_by_hand():
    # An output is held to its JSON types (1.616); a request a person writes keeps its lenient reading.
    assert _problems("output_restore_step", {"port": "5442"}), "text is no port in an answer"
    assert _problems("output_restore_step", {"dry_run": "true"})
    assert _problems("output_backup_stop_session", {"session_id": 57, "database": 7})
    assert not shared_objects.check_value({"kind": "boolean", "nullable": False}, "yes", where="request",
                                          field="confirm", in_config=False)


# --------------------------------------------------------------------------- #
# A field says one fact, never a label in a value's place (2.2, 1.617)
# --------------------------------------------------------------------------- #
def test_what_a_target_held_is_its_declared_object_with_each_fact_its_own_field():
    from dbabrain.common.restorestep import target_holds

    held = target_holds.Holds(True, False, "the cluster in /pg holds 1 database(s) of its own")

    answer = target_holds.answer(held, overwrite=True)

    assert answer == {"read": True, "empty": False, "replaced": True,
                      "what": "the cluster in /pg holds 1 database(s) of its own"}
    assert not _problems("output_restore_step", {"target_held": answer})


def test_a_target_held_given_as_one_sentence_is_a_finding():
    # What the step answered until 1.617: the facts read back out of a sentence.
    assert _problems("output_restore_step", {"target_held": "FREE is open - replaced (overwrite_existing is true)"})


def test_an_empty_target_is_never_said_replaced():
    from dbabrain.common.restorestep import target_holds

    assert target_holds.answer(target_holds.Holds(True, True, "empty"), overwrite=True)["replaced"] is False


@pytest.mark.parametrize("verdict", ["ok", "warnings", "failed", "unfinished"])
def test_an_imp_verdict_is_one_of_its_declared_words(verdict):
    assert not _problems("output_restore_step", {"imp_verdict": verdict})


def test_an_imp_verdict_the_reference_does_not_name_is_a_finding():
    assert _problems("output_restore_step", {"imp_verdict": "ended with warnings"})


def test_a_staging_cleanup_that_did_not_run_is_its_declared_object():
    from types import SimpleNamespace

    from dbabrain.backup_restore import restore_script

    job = SimpleNamespace(cleanup_retention=0, target_backup_dir="/stage")
    answer = restore_script.prune_staged_backups(job, target=None, catalog=None)

    assert answer["ran"] is False and answer["reason"] == "retention disabled"
    assert not _problems("output_staging_prune", answer)


def test_a_staging_cleanup_that_says_skipped_in_a_sentence_is_a_finding():
    # What it answered until 1.617.
    assert _problems("output_staging_prune", {"pruned": 0, "retention_seconds": 0, "skipped": "retention disabled"})


# --------------------------------------------------------------------------- #
# A prune's answer, its judged files and its cleanup (2.2, 1.618)
# --------------------------------------------------------------------------- #
def _listed(path, finished, kind="full"):
    return {"path": path, "kind": kind, "database_name": "APP", "size_bytes": 10, "finished_at": finished,
            "age_seconds": None}


def test_a_prune_plan_by_level_is_its_declared_object_with_its_windows_and_cutoffs():
    from dbabrain.lib.backupfiles_retention import plan_retention

    files = [_listed("/b/APP_FULL_1.bak", "2020-01-01 00:00:00"), _listed("/b/APP_FULL_2.bak", "2099-01-01 00:00:00"),
             _listed("/b/APP_LOG_1.trn", "2020-01-02 00:00:00", "log")]

    plan = plan_retention(files, retention_seconds=86400, mode="age", windows={"full": 86400, "log": None})

    assert plan["windows"] == {"full": 86400, "log": None} and plan["level_cutoffs"]["log"] is None
    assert {row["verdict"] for row in plan["obsolete"] + plan["keep"]} <= {"keep", "obsolete"}
    assert not _problems("output_backup_prune", plan)


def test_a_judged_file_with_a_verdict_the_reference_does_not_name_is_a_finding():
    row = {**_listed("/b/a.bak", "2020-01-01 00:00:00"), "verdict": "maybe", "reason": "x"}

    assert [p["field"] for p in _problems("output_backup_prune", {"keep": [row]})] == ["verdict"]


def test_a_cleanup_item_with_no_path_is_a_finding():
    cleanup = {"deleted": [], "already_gone": [], "would_delete": [], "not_deleted": [],
               "kept": [{"reason": "not in the catalog"}], "forced": []}

    assert [p["field"] for p in _problems("output_backup_prune", {"deleted": cleanup})] == ["path"]


def test_an_entry_that_only_reports_says_so_in_a_flag_and_a_reason(monkeypatch):
    # 2.2, 1.618: report_only held the sentence itself, where a flag belongs.
    from types import SimpleNamespace

    from dbabrain.backup_restore import prune

    job = SimpleNamespace(offload=None, label="PG_NIGHTLY", backup_id="PG", job="database", db_type="postgresql",
                          server_id="PG-1", backup_dir="/b", notify={}, hash_timeout_seconds=600, active=True)
    plan = {"counts": {"obsolete": 1, "keep": 2, "total": 3}, "retention_days": 7, "window": "7-day",
            "deleted": None}
    monkeypatch.setattr(prune, "load_backup_jobs", lambda _p: [job])
    monkeypatch.setattr(prune, "DbaBrainStore", SimpleNamespace(from_config=lambda c: None))
    monkeypatch.setattr(prune, "_load_secrets", lambda **k: {})
    monkeypatch.setattr(prune, "not_listable", lambda *a, **k: "")
    monkeypatch.setattr(prune, "emit_backup_restore_event", lambda **k: None)
    monkeypatch.setattr(prune, "resolve_backup_target", lambda *a, **k: None)
    monkeypatch.setattr(prune, "prune_job_request", lambda *a, **k: {})
    monkeypatch.setattr(prune, "_prune_one", lambda *a, **k: plan)
    monkeypatch.setattr(prune, "_record", lambda *a, **k: None)
    monkeypatch.setattr("dbabrain.db.lockdown_store.refuse_if_locked", lambda *a: None)
    monkeypatch.setattr("dbabrain.db.backup_catalog.BackupCatalogStore.from_config", classmethod(lambda cls, c: None))

    summary = prune.run_prune(app_config=None, config_path="x", apply=True)

    [entry] = summary["jobs"]
    assert entry["report_only"] is True and entry["reason"] == prune.REPORT_ONLY_REASON
    assert not _problems("output_prune_backups", summary)


def test_a_report_only_given_as_a_sentence_is_a_finding():
    job = {"job": "PG", "status": "done", "report_only": "PostgreSQL's prune only reports"}

    assert _problems("output_prune_backups", {"configured": 1, "pruned": 1, "obsolete": 0, "deleted": 0,
                                              "failed": 0, "skipped": 0, "kept_unknown": 0, "apply": True,
                                              "force": False, "mode": "age", "jobs": [job]})


# --------------------------------------------------------------------------- #
# A request's nested object is declared too: prepare-staging's chain (2.2, 1.619)
# --------------------------------------------------------------------------- #
def test_a_staging_chain_names_each_key_its_parser_reads():
    chain = {"db_type": "oracle", "backup_dir": "/u01/bk", "container": "", "oracle_home": "/u01/app/oracle/19c",
             "oracle_sid": "pridb1", "point_in_time": "", "databases": ["PDB1"]}

    assert not _problems("input_staging_chain", chain)
    assert not _problems("input_prepare_staging", {"chain": chain})


def test_a_staging_chain_with_a_key_nobody_reads_is_a_finding():
    # free_form until 1.619: a misspelt oracle_sid went through unread, and RMAN asked the default instance.
    problems = _problems("input_prepare_staging", {"chain": {"db_type": "oracle", "oracle_ssid": "pridb1"}})

    assert [p["field"] for p in problems] == ["oracle_ssid"], problems


def test_a_staging_chain_whose_databases_are_one_text_is_a_finding():
    assert _problems("input_staging_chain", {"db_type": "oracle", "databases": "PDB1"})


# --------------------------------------------------------------------------- #
# The declaration lives on the step, in the product (2.2, 1.636)
# --------------------------------------------------------------------------- #
_STEP_MODULES = ("dbabrain.common.backup", "dbabrain.common.backup.stop", "dbabrain.common.restorestep",
                 "dbabrain.common.verifyrestore", "dbabrain.common.filechecksum", "dbabrain.common.filecopy",
                 "dbabrain.common.listfiles", "dbabrain.common.backupfiles", "dbabrain.lib.backupfiles_retention",
                 "dbabrain.lib.cleanup_retention", "dbabrain.db.backup_catalog", "dbabrain.backup_restore.backup",
                 "dbabrain.backup_restore.restore_script", "dbabrain.backup_restore.prune",
                 "dbabrain.backup_restore.verified_cleanup", "dbabrain.backup_restore.offload",
                 "dbabrain.backup_restore.workflow", "dbabrain.backup_restore.adopt",
                 "dbabrain.backup_restore.chain_coordinates", "dbabrain.backup_restore.server_metadata")


def _declared_steps():
    import importlib
    import inspect

    found = {}
    for module_name in _STEP_MODULES:
        module = importlib.import_module(module_name)
        for name, value in vars(module).items():
            if callable(value) and getattr(value, "__declared__", None):
                found[f"{module_name}.{name}"] = value.__declared__
            if inspect.isclass(value) and value.__module__ == module_name:
                for attribute, member in vars(value).items():
                    if getattr(member, "__declared__", None):
                        found[f"{module_name}.{value.__name__}.{attribute}"] = member.__declared__
    return found


def test_every_backup_and_restore_step_carries_its_declared_answer_in_the_product():
    """The answers the suite once checked by wrapping each step for the tests alone (conftest, 1.616-1.633) are
    checked by the step itself since 1.636: a run on a node validates them exactly as a test does."""
    from dbabrain.lib import models

    steps = _declared_steps()

    assert len(steps) >= 31, sorted(steps)
    assert steps["dbabrain.backup_restore.backup.run_claimed_backup_job"]["attribute"] == "metadata"
    assert steps["dbabrain.db.backup_catalog.BackupCatalogStore.record_rman_chain"]["answers"] == \
        "output_rman_chain_record"
    assert all(declaration["answers"] in models.MODELS for declaration in steps.values())
