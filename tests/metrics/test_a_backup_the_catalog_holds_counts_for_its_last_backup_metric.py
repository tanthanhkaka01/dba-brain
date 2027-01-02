"""A backup dbabrain took and still holds counts for its last-backup metric, even after it left its server.

POSTGRES_BACKUP_LAST_RESULT's script reads the base backups on the server's own disk. Once an offload copied a
FULL to the backup repository and deleted it at its source - which every entry does (offload_delete_source) -
the script saw no FULL, and the store's page read "Backup 0/1 compliant - the_store_db: no FULL backup on
record" over a FULL done on 2026-12-12 and verified on 100.118 (ORD 559, 2026-12-16). The operator, the same
day: the metric reads the catalog itself through its ``store_reads`` (``source: backup_catalog``) and its
grader decides - never a page or ``lib.backup_policy`` adding evidence the metric did not write. A level
groups what the policy judges: an Oracle ``full`` may be an ``exp`` dump, so the file types travel with each
backup and the metric's ``CATALOG_FILE_TYPES`` says which count.
"""

from __future__ import annotations

import copy
import datetime
import importlib.util
import json
from pathlib import Path

import pytest
from conftest import restore_run

from dbabrain.db.backup_catalog import BackupCatalogStore, held_backup_reads
from dbabrain.lib import backup_policy, store_reads_upgrade
from dbabrain.lib.interval_rates import message_fields
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricTarget

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
GRADER = REPO / "dbabrain" / "metrics" / "collectors" / "graders" / "backup_last_result.py"
CODE = "POSTGRES_BACKUP_LAST_RESULT"
UTC = datetime.timezone.utc
AS_OF = "2026-12-16T06:00:00Z"
POLICY = {"defaults": {"types": {"FULL": {"required": True, "warn_hours": 192, "critical_hours": 240},
                                 "LOG": {"required": True, "warn_hours": 1, "critical_hours": 4}}}}
TARGET = MetricTarget(target_id="ACME-PG/the_store_db", server_id="ACME-PG", ip="192.0.2.15",
                      db_type="postgresql", db_name="", credential_name="", platform="linux",
                      container_name="the_store_db")


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


grader = _load(GRADER)
ENV = {"CATALOG_FILE_TYPES": "FULL_BASE,INCR_BASE,WAL", "CATALOG_EXPORT_TYPES": "EXP_DUMP,EXPDP_DUMP"}


def _row(backup_type: str, finish: str, age: int) -> dict:
    """A row as the script writes it: UTC finish, the age in whole hours."""
    return {"metric_item": f"the_store_db / {backup_type}", "metric_value": str(age),
            "metric_unit": "hours_since_last_backup", "status": "OK",
            "message": f"database=the_store_db, recovery_model=FULL, backup_type={backup_type}, "
                       f"backup_finish_date={finish}"}


def _script_rows() -> list[dict]:
    """What the script wrote on the store that day: no FULL on its disk, a DIFF the night before, live WAL."""
    return [_row("FULL", "NULL", -1), _row("DIFF", "2026-12-15 18:01:40, backup_set=20261215T180000Z_INCR", 12),
            _row("LOG", "2026-12-16 05:59:00", 0)]


def _backup(run: int, level: str, ended: str, *, types=("FULL_BASE",), database="cluster") -> dict:
    return {"backup_run_id": run, "database_name": database, "level": level, "file_types": list(types),
            "backup_id": "PG_STORE", "ended_at": ended, "offload_state": "verified", "offload_server_id": "REPO",
            "newest_verified_at": ended}


def _graded(backups, *, rows=None, state="ok", env=ENV, **extra) -> dict[str, dict]:
    handover = {"state": state, "as_of": AS_OF, "backups": backups, **extra}
    out = grader.grade({"rows": rows if rows is not None else _script_rows()}, handover, env)
    return {row["metric_item"].split(" / ")[1]: row for row in out}


# --------------------------------------------------------------------------- the grader


def test_a_full_the_script_no_longer_sees_is_answered_by_the_catalog_and_names_its_run():
    full = _graded([_backup(22837, "full", "2026-12-12T18:06:53Z")])["FULL"]
    fields = message_fields(full["message"])
    assert full["metric_value"] == "83", "hours from the catalog's end to the hand-over's moment, both UTC"
    assert fields["backup_finish_date"] == "2026-12-12 18:06:53Z" and fields["evidence"] == "backup_catalog"
    assert (fields["offload"], fields["kept_on"]) == ("verified", "REPO"), "and where its copy stands"
    assert (fields["source_metric"], fields["source_ids"], fields["source_at"]) == (
        "backup_catalog", "22837", "2026-12-12T18:06:53Z")
    assert fields["database"] == "the_store_db" and fields["backup_type"] == "FULL"


def test_the_policy_then_reads_the_full_from_the_metrics_own_row():
    rows = [{**row, "metric_code": CODE, "collected_at": AS_OF}
            for row in _graded([_backup(22837, "full", "2026-12-12T18:06:53Z")]).values()]
    as_of = datetime.datetime(2026, 12, 16, 6, 0, tzinfo=UTC)
    [database] = backup_policy.evaluate_backup_policy(rows, server_id="PG", policy=POLICY, as_of_utc=as_of)["databases"]
    assert database["status"] == "OK" and "no FULL" not in database["reason"], database


def _by_the_server(row: dict) -> dict:
    """``row`` as it is when dbabrain took none: the server's own history, said as such."""
    return {**row, "message": row["message"] + ", evidence=server_history"}


def test_where_dbabrain_backs_a_cluster_up_its_catalog_decides_and_not_a_directory_beside_it():
    """The entry's newest incremental is the backup that has a copy; a newer directory on the disk is not dbabrain's
    (2.7.0.43 - until then the newer of the two was taken, whoever wrote it)."""
    diff = message_fields(_graded([_backup(24000, "diff", "2026-12-14T18:00:00Z", types=("INCR_BASE",))])["DIFF"]["message"])
    assert (diff["source_ids"], diff["backup_finish_date"]) == ("24000", "2026-12-14 18:00:00Z")


def test_a_level_counts_only_by_a_file_type_the_metric_names():
    other = _graded([_backup(1, "full", "2026-12-15T12:59:32Z", types=("CONTROLFILE",))])["FULL"]
    assert other == _by_the_server(_script_rows()[0])


def test_an_export_answers_only_where_it_is_the_one_kind_of_backup():
    dump = _backup(1, "full", "2026-12-15T12:59:32Z", types=("EXP_DUMP",))
    alone = message_fields(_graded([dump])["FULL"]["message"])
    assert (alone["taken_as"], alone["source_ids"]) == ("export", "1")
    beside = _graded([dump, _backup(2, "diff", "2026-12-14T18:00:00Z", types=("INCR_BASE",))])["FULL"]
    assert beside == _by_the_server(_script_rows()[0]), "a dump is no base an incremental or a log builds on"


def test_a_database_the_catalog_names_answers_only_its_own_row():
    other = _graded([_backup(1, "full", "2026-12-15T00:00:00Z", database="OTHER")])["FULL"]
    assert other == _by_the_server(_script_rows()[0])
    own = _graded([_backup(2, "full", "2026-12-15T00:00:00Z", database="THE_STORE_DB")])["FULL"]
    assert message_fields(own["message"])["source_ids"] == "2"


def test_a_catalog_that_could_not_be_read_is_named_in_every_row():
    rows = _graded([], state="store_error", error="OperationalError: no route, port 5433")
    assert all(message_fields(row["message"])["catalog_state"].startswith("store_error: OperationalError")
               for row in rows.values())
    assert rows["FULL"]["metric_value"] == "-1", "nothing is made up from a catalog not read"


def test_a_metric_that_names_no_file_type_says_so_instead_of_counting_any():
    rows = _graded([_backup(22837, "full", "2026-12-12T18:06:53Z")], env={})
    assert message_fields(rows["FULL"]["message"])["catalog_state"].startswith("not_configured")


# --------------------------------------------------------------------------- the catalog read


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "c.sqlite")
    store.initialize()
    return store


def _take(catalog, level, file_types, ended, *, status="DONE", server="PG", **file_state):
    run = catalog.start_backup_run(backup_id="E", server_id=server, engine="postgresql", level=level,
                                   started_at=ended)
    for file_type in file_types:
        file_id = catalog.record_backup_file(
            server_id=server, backup_id="E", backup_run_id=run, database_name="cluster", engine="postgresql",
            file_name=f"{level}{ended}{file_type}", file_type=file_type, file_path=f"/b/{level}{ended}{file_type}",
            checksum_after_backup="a" * 64, verdict="ok", size_bytes=10, backup_ended_at=ended)
        if file_state:
            catalog.set_backup_file(file_id, **file_state)
    catalog.finish_backup_run(run, status=status, ended_at=ended)
    return run


def test_the_catalog_hands_the_newest_held_done_backup_of_each_level_with_its_file_types(catalog):
    _take(catalog, "full", ["FULL_BASE"], "2026-12-05T18:00:00Z", state="pruned")  # held nowhere
    verified = _take(catalog, "full", ["FULL_BASE", "MANIFEST"], "2026-12-12T18:00:00Z", state="pruned",
                     offload_state="verified", offload_server_id="REPO", offload_path="/mnt/nas/PG/full",
                     offload_run_id=restore_run(catalog, 1), offload_verified_at="2026-12-12T18:15:00Z")
    _take(catalog, "full", ["FULL_BASE"], "2026-12-14T18:00:00Z", status="ERROR")
    diff = _take(catalog, "diff", ["INCR_BASE"], "2026-12-15T18:00:00Z")
    _take(catalog, "diff", ["INCR_BASE"], "2026-12-15T19:00:00Z", server="OTHER")

    def read(**changes):
        asked = {"server_id": "PG", "levels": None, "statuses": ["DONE"], "reads": 1,
                 "newer_than": "2026-11-01T00:00:00Z", **changes}
        with catalog.connect() as conn:
            return held_backup_reads(conn, **asked)

    assert [(row["backup_run_id"], row["level"], row["file_types"], row["ended_at"]) for row in read()] == [
        (diff, "diff", ["INCR_BASE"], "2026-12-15T18:00:00Z"),
        (verified, "full", ["FULL_BASE", "MANIFEST"], "2026-12-12T18:00:00Z")]
    assert [row["level"] for row in read(levels=["full"])] == ["full"]
    assert read(newer_than="2026-12-13T00:00:00Z") == read(levels=["diff"]), "older than the age asked: not handed"
    assert len(read(statuses=["DONE", "ERROR"], levels=["full"], reads=2)) == 2


def test_the_engine_hands_the_catalog_read_and_only_its_run_ids():
    seen = {}

    class Reader:
        def fetch_catalog_reads(self, **asked):
            seen.update(asked)
            return [{"backup_run_id": 22837, "database_name": "cluster", "level": "full",
                     "file_types": ["FULL_BASE"], "backup_id": "E", "metadata": "x", "ended_at": "2026-12-12T18:06:53Z"}]

    metric = {m.metric_code: m for m in load_metric_definitions(SHIPPED)}[CODE]
    collector._STORE_READER[0] = Reader()
    try:
        text, handed = collector._store_handover(metric, TARGET)
        no_server = MetricTarget(**{**TARGET.__dict__, "server_id": ""})
        without = json.loads(collector._store_handover(metric, no_server)[0])
    finally:
        collector._STORE_READER[0] = None
    body = json.loads(text)
    assert body["state"] == "ok" and body["source"] == "backup_catalog" and body["server_id"] == "ACME-PG"
    assert handed == {"22837"} and "metadata" not in body["backups"][0], "only the declared fields travel"
    assert seen["server_id"] == "ACME-PG" and seen["levels"] == ["full", "diff", "log"] and seen["statuses"] == ["DONE"]
    assert without["state"] == "store_error" and "no server_id" in without["error"]


# --------------------------------------------------------------------------- the declaration


def test_the_shipped_metric_grades_its_script_against_the_catalog():
    metric = {m.metric_code: m for m in load_metric_definitions(SHIPPED)}[CODE]
    assert metric.collector_type == "docker" and metric.grader.file == "graders/backup_last_result.py"
    assert metric.store_reads["source"] == "backup_catalog" and metric.store_reads["metric_code"] is None


@pytest.mark.parametrize(("change", "refusal"), [
    (lambda reads: reads.update(metric_code=CODE), "metric_code is null for a backup_catalog read"),
    (lambda reads: reads.update(target="same"), "target is same_server for a backup_catalog read"),
    (lambda reads: reads.update(items=["incr"]), "items: backup levels"),
    (lambda reads: reads.update(fields=["message"]), "fields: of a catalog backup"),
    (lambda reads: reads.update(statuses=["OK"]), "statuses must list a backup run statuses"),
])
def test_a_catalog_read_is_declared_as_the_catalog_is_kept(tmp_path, change, refusal):
    document = json.loads(SHIPPED.read_text(encoding="utf-8"))
    document["metrics"] = [item for item in document["metrics"] if item["metric_code"] == CODE]
    change(document["metrics"][0]["store_reads"])
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(Exception) as caught:
        load_metric_definitions(path)
    assert refusal in str(caught.value)


def test_a_source_its_model_does_not_know_leaves_the_metric_out(tmp_path, capsys):
    document = json.loads(SHIPPED.read_text(encoding="utf-8"))
    document["metrics"] = [item for item in document["metrics"] if item["metric_code"] in (CODE, "BACKUP_AGE")]
    next(item for item in document["metrics"] if item["metric_code"] == CODE)["store_reads"]["source"] = "elsewhere"
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert [metric.metric_code for metric in load_metric_definitions(path)] == ["BACKUP_AGE"]
    assert "source: Input should be 'metric_results', 'metric_results_by_day' or 'backup_catalog'" in capsys.readouterr().err


def test_upgrade_states_the_source_a_declaration_read_and_gives_the_backup_metric_its_grader():
    shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
    node = copy.deepcopy(shipped)
    for item in node["metrics"]:
        if (item.get("store_reads") or {}).get("source") == "metric_results":  # The one source there was.
            item["store_reads"].pop("source")
        if item["metric_code"] == CODE:
            for key in ("store_reads", "grader", "collector_env"):
                item.pop(key, None)
    changes = store_reads_upgrade.state_store_reads(node, shipped)
    assert node["metrics"] == shipped["metrics"], "a node upgraded reads as the shipped catalogue"
    assert {change["field"] for change in changes} >= {"source", "store_reads, grader", "CATALOG_FILE_TYPES"}
    assert store_reads_upgrade.state_store_reads(node, shipped) == [], "a second pass changes nothing"
