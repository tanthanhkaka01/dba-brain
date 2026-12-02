"""A metric batch asks a target that refused its connection once, not once per metric (1.5.0, 1.457).

Why it matters: a SQL Server at an address that answered nothing cost ~36 connect attempts a pass - one
per metric, ODBC then pymssql, each to its timeout - over a minute for one fact (the operator's walk of a
new install of 1.4.0, 2026-11-30). Every item still answers with the failure, the same message and the
connect phase, so each row is graded and signed exactly as before; only the asking stops.
"""

from __future__ import annotations

from dbabrain.common import metric_batch

TARGET = {"target_id": "ACME-192-0-2-9/sqlserver/MSSQLSERVER", "db_type": "sqlserver", "host": "192.0.2.9",
          "port": 1433, "database": "master", "username": "dba_monitor", "password": "x"}


def _items(count):
    return [{"id": str(n), "kind": "sql", "sql": "SELECT 1", "timeout_seconds": 5} for n in range(count)]


def test_three_metrics_of_a_target_that_refused_ask_it_once(monkeypatch):
    attempts = []

    def refuse(**kwargs):
        attempts.append(kwargs["database"])
        raise OSError("Unable to connect: Adaptive Server is unavailable or does not exist")

    monkeypatch.setattr(metric_batch.db_connect, "connect_engine", refuse)

    answer = metric_batch.run({"target": TARGET, "items": _items(3)})

    assert attempts == ["master"]
    errors = [item["error"] for item in answer["items"]]
    assert len(errors) == 3
    assert {error["failure_phase"] for error in errors} == {"connect"}
    assert len({error["message"] for error in errors}) == 1
    assert errors[0]["message"].startswith("Connection failed:")


def test_the_next_batch_asks_again(monkeypatch):
    attempts = []

    def refuse(**kwargs):
        attempts.append(kwargs["database"])
        raise OSError("refused")

    monkeypatch.setattr(metric_batch.db_connect, "connect_engine", refuse)

    metric_batch.run({"target": TARGET, "items": _items(2)})
    metric_batch.run({"target": TARGET, "items": _items(2)})

    assert attempts == ["master", "master"]


def test_a_database_that_refused_does_not_stand_for_another(monkeypatch):
    # PostgreSQL's per-database walk: one database refusing (dropped, no CONNECT right) costs only itself.
    asked = []

    class Connection:
        def close(self):
            pass

    def connect(**kwargs):
        asked.append(kwargs["database"])
        if kwargs["database"] == "gone":
            raise OSError("database \"gone\" does not exist")
        return Connection()

    monkeypatch.setattr(metric_batch.db_connect, "connect_engine", connect)

    for database in ("gone", "gone", "sales"):
        try:
            metric_batch._connect(TARGET, database, timeout=5)
        except metric_batch.ItemFailure:
            pass

    assert asked == ["gone", "gone", "sales"]  # outside a batch nothing is remembered

    token = metric_batch._CONNECT_FAILED.set({})
    try:
        asked.clear()
        for database in ("gone", "gone", "sales"):
            try:
                metric_batch._connect(TARGET, database, timeout=5)
            except metric_batch.ItemFailure:
                pass
    finally:
        metric_batch._CONNECT_FAILED.reset(token)

    assert asked == ["gone", "sales"]
