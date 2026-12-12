"""Running a PostgreSQL metric against every database, not just the one it happened to connect to.

PostgreSQL cannot read another database's catalog from one connection. `_metric_database` sends a
PostgreSQL metric to `connection_info.database`, falling back to `postgres` — and no target in
this estate sets it. So every per-database PostgreSQL metric was describing `postgres`, which on
the PGLAB cluster holds no user tables at all, while the real data sat in `dbabrain` where nothing
looked. Four metrics reported OK from an empty database
- four metrics reporting OK from a database with nothing in it.

SQL Server never had this problem: it iterates databases inside the SQL, with a cursor and USE.
PostgreSQL needs a connection each, so the loop moved into the collector and is opted into per
variant — because iterating a *cluster-wide* metric would store the same rows once per database.

What these tests pin is mostly the failure behaviour. A loop that gives up on the first bad
database, or that silently visits a subset, would reintroduce the exact fault being fixed: a
partial answer that reads like a complete one.
"""

import pytest

from dbabrain.common import metric_batch
from dbabrain.lib.event_policy import PHASE_CONNECT, PHASE_EXECUTE
from dbabrain.metrics import executor
from dbabrain.metrics.models import MetricTarget


def _target(db_type="postgresql", database=None):
    info = {"database": database} if database else {}
    return MetricTarget(
        target_id="t/postgresql/db", server_id="PGLAB", ip="10.0.0.1", db_type=db_type,
        db_name="", credential_name="cred", port=5432, connection_info=info,
        credential={"username": "u", "password_ref": "R"},
    )


@pytest.fixture
def visited(monkeypatch):
    """Record which database each connection was pointed at.

    The walk runs in `common.cli metric-batch` since 0.24.0 (conftest runs it in this process),
    so the fakes replace its one-database run and its listing; a failure is raised the way the
    real one is - with the prefix the metrics app has always stored.
    """
    seen: list[str] = []

    def fake_execute(target, database, sql_text, *, timeout, max_rows, timing=None):
        seen.append(database)
        if database == "broken":
            raise metric_batch.ItemFailure("SQL execution failed: relation does not exist",
                                           phase=PHASE_EXECUTE, kind="execute")
        if database == "locked":
            raise metric_batch.ItemFailure("Connection failed: permission denied for database",
                                           phase=PHASE_CONNECT, kind="connect")
        return [{"metric_item": f"{database}.idx", "metric_value": "1", "metric_unit": "idx_scan",
                 "status": "OK", "message": f"db={database}"}], False

    monkeypatch.setattr(metric_batch, "_execute", fake_execute)
    monkeypatch.setattr(executor, "resolve_password", lambda *_a, **_k: "pw")
    return seen


def _databases(monkeypatch, names):
    monkeypatch.setattr(metric_batch, "_list_databases", lambda *_a, **_k: list(names))


def test_the_sql_runs_once_per_database(monkeypatch, visited):
    _databases(monkeypatch, ["postgres", "dbabrain", "test01"])

    rows = executor.execute_metric_sql(
        target=_target(), sql_text="SELECT 1", secrets={}, per_database=True)

    assert visited == ["postgres", "dbabrain", "test01"]
    assert [row["metric_item"] for row in rows] == ["postgres.idx", "dbabrain.idx", "test01.idx"]


def test_without_the_flag_nothing_changes(monkeypatch, visited):
    """The default path must stay exactly as it was — one connection, the resolved database."""
    _databases(monkeypatch, ["postgres", "dbabrain"])

    rows = executor.execute_metric_sql(
        target=_target(database="dbabrain"), sql_text="SELECT 1", secrets={})

    assert visited == ["dbabrain"]
    assert len(rows) == 1


def test_a_non_postgres_target_never_iterates(monkeypatch, visited):
    """SQL Server reaches every database from one connection; looping would store each row twice."""
    _databases(monkeypatch, ["a", "b", "c"])

    executor.execute_metric_sql(
        target=_target(db_type="sqlserver"), sql_text="SELECT 1", secrets={}, per_database=True)

    assert len(visited) == 1


def test_one_unreadable_database_costs_only_its_own_rows(monkeypatch, visited):
    """The same rule `load_metric_targets` applies to a broken cmd_access. A database dropped
    mid-run, or one this login cannot enter, must not take the rest of the cluster with it."""
    _databases(monkeypatch, ["dbabrain", "broken", "test01"])

    rows = executor.execute_metric_sql(
        target=_target(), sql_text="SELECT 1", secrets={}, per_database=True)

    assert visited == ["dbabrain", "broken", "test01"]
    assert [row["metric_item"] for row in rows] == [
        "dbabrain.idx", "broken :: collection failed", "test01.idx"]


def test_a_failed_database_is_reported_not_skipped(monkeypatch, visited):
    """Silently dropping it is the failure this whole change exists to remove: a partial
    inventory that reads exactly like a complete one."""
    _databases(monkeypatch, ["locked"])

    rows = executor.execute_metric_sql(
        target=_target(), sql_text="SELECT 1", secrets={}, per_database=True)

    assert rows[0]["status"] == "WARNING"
    assert "permission denied" in rows[0]["message"]


def test_passing_the_database_cap_is_stated_rather_than_swallowed(monkeypatch, visited):
    _databases(monkeypatch, [f"db{n}" for n in range(executor.MAX_DATABASES_PER_METRIC + 3)])

    rows = executor.execute_metric_sql(
        target=_target(), sql_text="SELECT 1", secrets={}, per_database=True)

    assert len(visited) == executor.MAX_DATABASES_PER_METRIC
    truncated = [row for row in rows if row["metric_item"] == "databases :: truncated"]
    assert len(truncated) == 1
    assert truncated[0]["status"] == "WARNING"
    assert "db52" in truncated[0]["message"]


def test_the_caller_s_target_is_not_left_pointing_at_the_last_database(monkeypatch, visited):
    """A mutation here would silently redirect every metric collected after this one."""
    _databases(monkeypatch, ["dbabrain", "test01"])
    target = _target(database="postgres")

    executor.execute_metric_sql(
        target=target, sql_text="SELECT 1", secrets={}, per_database=True)

    assert target.connection_info["database"] == "postgres"


def test_a_failed_database_keeps_the_words_its_failure_was_stored_with():
    """The row's message is what an operator reads and what the error signature is taken from."""
    rows = executor._per_database_rows({"databases": [{"name": "locked", "error": {
        "message": "Connection failed: permission denied for database"}}], "skipped": []},
        target=_target(), max_rows=0)
    assert rows[0]["message"] == ("db=locked, collection failed: Connection failed: permission "
                                  "denied for database")


def test_per_database_is_refused_on_any_engine_but_postgresql(tmp_path):
    """Every other engine reaches its databases from one connection, so iterating would collect
    the same rows N times and store them as N databases' worth of findings. The catalog refuses
    the flag rather than the executor quietly ignoring it, so the mistake is caught at load."""
    import json

    from dbabrain.metrics.definitions import load_metric_definitions

    sql_dir = tmp_path / "sql" / "sqlserver"
    sql_dir.mkdir(parents=True)
    (sql_dir / "x.sql").write_text("SELECT 1", encoding="utf-8")
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps({"metrics": [{
        "metric_code": "X", "db_type": "sqlserver", "category": "maintenance",
        "default_importance": 1, "active": True, "collector_type": "sql",
        "variants": [{"name": "mssql", "db_type": "sqlserver", "supported": True,
                      "file": "sqlserver/x.sql", "per_database": True}],
    }]}), encoding="utf-8")

    with pytest.raises(Exception) as err:
        load_metric_definitions(path, sql_dir=tmp_path / "sql")

    assert "per_database is PostgreSQL-only" in str(err.value)
