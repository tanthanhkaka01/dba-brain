"""One backup entry that cannot be read stops only itself (2.2, 1.622).

The operator, 2026-12-15, after ``offload_delete_source`` true on an RMAN entry (A1A_ORA_RAC01_PRIDB_DB) was
pushed to the worker and every backup pass failed on it for 18 minutes - 267 errors, no backup, no offload:
*the loader refuses that case; then it should not run that case, and the other backups should still run.*

So the loader keeps such an entry out, with its reason (``output_refused_backup_entry``), and loads the rest;
a pass says each active one once per reason, and says it again when it loads; asked for by id, it answers
why; ``list-backups`` names it. Registering an entry still loads the whole document strictly - a document
with an entry the loader keeps out is never written. And the estate's own configuration keeps none out.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.backup_restore import backup as B
from dbabrain.lib import shared_objects

REPO_ROOT = Path(__file__).resolve().parents[2]


def _document(*bad: dict) -> dict:
    document = json.loads((REPO_ROOT / "data" / "restore_config.example.json").read_text(encoding="utf-8"))
    good = next(e for e in document["backup_restore"]["backups"] if e["backup_id"] == "ACME_SALESDB_BASEBACKUP")
    good["active"] = True  # the example ships it off, and its jobs
    for job in good["jobs"]:
        job["active"] = True
    entries = [good]
    for index, fields in enumerate(bad):
        entries.append({**json.loads(json.dumps(good)), "backup_id": f"BAD_{index}", **fields})
    document["backup_restore"]["backups"] = entries
    return document


def _write(tmp_path, document) -> Path:
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


# The 14:40Z case: an RMAN Oracle entry told to delete its pieces by file.
RMAN_DELETING_BY_FILE = {"db_type": "oracle", "record_chain": False, "oracle_sid": "PRIDB1",
                         "offload_delete_source": True}


def test_an_entry_the_loader_refuses_is_kept_out_and_every_other_entry_loads(tmp_path):
    path = _write(tmp_path, _document(RMAN_DELETING_BY_FILE))

    jobs = B.load_backup_jobs(path)

    assert {job.backup_id for job in jobs} == {"ACME_SALESDB_BASEBACKUP"}, "the good entry still runs"
    [refused] = jobs.refused
    assert (refused["backup_id"], refused["index"], refused["active"]) == ("BAD_0", 1, True)
    assert "offload_delete_source cannot be true on an RMAN Oracle entry" in refused["reason"]
    assert not shared_objects.check_record("output_refused_backup_entry", refused, where="refused",
                                           in_config=False), "the refusal is its declared object"
    with pytest.raises(ValueError, match="cannot be true on an RMAN"):
        B.load_backup_jobs(path, strict=True)


@pytest.mark.parametrize("bad, said", [
    ({"record_chain": "yes"}, "record_chain must be true or false"),
    # Since P4 the entry's model refuses it before the loader reads it, and says so in its own words.
    ({"server_id": ""}, "server_id: Value error, must not be empty"),
    ({"jobs": []}, "requires a non-empty jobs array"),
    ({"active": False, "record_chain": "yes"}, "record_chain must be true or false"),
])
def test_any_entry_that_cannot_be_read_is_kept_out_with_its_reason(tmp_path, bad, said):
    jobs = B.load_backup_jobs(_write(tmp_path, _document(bad)))
    assert [job.backup_id for job in jobs if job.backup_id != "ACME_SALESDB_BASEBACKUP"] == []
    [refused] = jobs.refused
    assert said in refused["reason"] and refused["active"] is bad.get("active", True)


def test_a_job_named_twice_keeps_its_entry_out_and_not_the_others(tmp_path):
    document = _document({})
    bad = document["backup_restore"]["backups"][1]
    bad["jobs"] = [bad["jobs"][0], dict(bad["jobs"][0])]
    jobs = B.load_backup_jobs(_write(tmp_path, document))
    assert {job.backup_id for job in jobs} == {"ACME_SALESDB_BASEBACKUP"}
    assert "Duplicate backup job" in jobs.refused[0]["reason"]


def test_asked_for_by_id_a_kept_out_entry_answers_why(tmp_path):
    path = _write(tmp_path, _document(RMAN_DELETING_BY_FILE))
    with pytest.raises(ValueError, match="backup entry BAD_0 cannot be read, so it does not run: .*RMAN"):
        B.plan_backup_pass(app_config=None, config_path=path, logger=None, backup_id="BAD_0", job_name=None,
                           force=False, dry_run=False)


def test_list_backups_names_each_kept_out_entry_with_why(tmp_path):
    from dbabrain.backup_restore.cli import _format_backup_list

    text = _format_backup_list(B.load_backup_jobs(_write(tmp_path, _document(RMAN_DELETING_BY_FILE))))
    assert "Kept out - their configuration cannot be read (1):" in text
    assert "- BAD_0: " in text and "ACME_SALESDB_BASEBACKUP" in text


def _row(log_id, error_text=None):
    return {"log_id": log_id, "error_text": error_text}


@pytest.fixture
def said(monkeypatch):
    events: list[dict] = []
    monkeypatch.setattr(B, "emit_backup_restore_event", lambda **kw: events.append(kw))
    return events


REFUSED = [{"backup_id": "RAC", "index": 33, "active": True, "reason": "RMAN owns its pieces"},
           {"backup_id": "OFF", "index": 34, "active": False, "reason": "record_chain must be true or false"}]
CODE = "backup_restore.entry_refused.RAC"


def test_a_kept_out_entry_is_said_once_per_reason_never_on_every_pass(said):
    """267 errors in 18 minutes was the same sentence on every pass: the first is said, the rest are not."""
    first = B.say_refused_entries(app_config=None, logger=None, refused=REFUSED, latest_runs={})
    assert first == [{"backup_id": "RAC", "phase": "ERROR", "reason": "RMAN owns its pieces"}], \
        "an inactive entry runs nothing, so is not alerted"
    assert said[0]["command"] == "entry_refused.RAC" and said[0]["error_text"] == "RMAN owns its pieces"
    for item in first:
        assert not shared_objects.check_record("output_refused_entry_said", item, where="said", in_config=False)

    again = B.say_refused_entries(app_config=None, logger=None, refused=REFUSED,
                                  latest_runs={f"{CODE}.error": _row(5, "RMAN owns its pieces")})
    assert again == [] and len(said) == 1

    other = [{**REFUSED[0], "reason": "another reason"}]
    assert B.say_refused_entries(app_config=None, logger=None, refused=other,
                                 latest_runs={f"{CODE}.error": _row(5, "RMAN owns its pieces")})[0]["phase"] == "ERROR"


def test_an_entry_that_loads_again_is_said_once(said):
    loads = B.say_refused_entries(app_config=None, logger=None, refused=[],
                                  latest_runs={f"{CODE}.error": _row(5, "RMAN owns its pieces")})
    assert loads == [{"backup_id": "RAC", "phase": "END", "reason": None}] and said[0]["phase"] == "END"
    assert B.say_refused_entries(app_config=None, logger=None, refused=[],
                                 latest_runs={f"{CODE}.error": _row(5, "x"), f"{CODE}.end": _row(6)}) == []
    refused_again = B.say_refused_entries(app_config=None, logger=None, refused=REFUSED[:1],
                                          latest_runs={f"{CODE}.error": _row(5, "RMAN owns its pieces"),
                                                       f"{CODE}.end": _row(6)})
    assert refused_again[0]["phase"] == "ERROR", "refused after it loaded again is said again"


def test_registering_still_refuses_a_document_with_an_entry_kept_out(tmp_path):
    from dbabrain.backup_restore import registration

    path = _write(tmp_path, _document(RMAN_DELETING_BY_FILE))
    with pytest.raises(Exception, match="RMAN"):
        registration._validate(path, json.loads(path.read_text(encoding="utf-8")),
                               lambda candidate: B.load_backup_jobs(candidate, strict=True))


def test_the_estates_configuration_keeps_no_backup_entry_out():
    path = REPO_ROOT / "data" / "restore_config.json"
    if not path.exists():
        pytest.skip("no estate configuration in this tree")
    refused = B.load_backup_jobs(path).refused
    assert not refused, "entries the loader keeps out - they back up nothing:\n" + "\n".join(
        f"{item['backup_id']}: {item['reason']}" for item in refused)

