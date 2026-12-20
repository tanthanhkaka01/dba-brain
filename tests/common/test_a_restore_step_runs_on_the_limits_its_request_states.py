"""A restore step and the restore check run on the limits their request states - none of their own (1.518
phase 3b, the operator 2026-12-09: *the code defaults nothing*).

RMAN, the PostgreSQL rebuild or combine and the WAL replay ran under two hours and half an hour written
in the steps, and the check's state query under five minutes, whenever ``restore-by-id`` passed nothing -
which it never did. A 2 TB restore and a 200 MB one got the same two hours, and the configuration that
ran them said neither. The entry states each now and the request carries it; a request without one is
refused by name before anything is reached (rules R09: a ``common`` command works from its request alone).
"""

from __future__ import annotations

import pytest

from dbabrain.common import verifyrestore
from dbabrain.common.restorestep import RestoreStepError, restore_step, stated_seconds
from dbabrain.lib.restore import stated as S


@pytest.mark.parametrize("value", [None, 0, 59, "7200", True])
def test_a_step_limit_left_out_or_malformed_is_refused_by_name(value):
    request = {} if value is None else {"timeout_seconds": value}
    with pytest.raises(RestoreStepError, match="timeout_seconds states how long RMAN may run"):
        stated_seconds(request, "timeout_seconds", what="how long RMAN may run")


def test_a_stated_limit_is_the_one_used():
    assert stated_seconds({"recovery_timeout_seconds": 5400}, "recovery_timeout_seconds", what="x") == 5400


def test_an_oracle_restore_without_its_limit_is_refused_before_rman_is_reached(monkeypatch):
    from dbabrain.common.restorestep import oracle

    monkeypatch.setattr(oracle, "run", lambda *_a, **_k: pytest.fail("reached the host"))
    with pytest.raises(RestoreStepError, match="timeout_seconds"):
        restore_step("full", {"db_type": "oracle", "mode": "duplicate", "oracle_sid": "FREE", "host": {},
                              "oracle_home": "/u01/app/oracle/product/home",
                              "backup_path": "/b/acme", "backup_location": "/b/acme"})


@pytest.mark.parametrize("engine", ["oracle", "postgresql"])
def test_the_restore_check_states_how_long_its_state_query_may_take(monkeypatch, engine):
    monkeypatch.setattr(verifyrestore, "run", lambda *_a, **_k: pytest.fail("reached the host"))
    with pytest.raises(verifyrestore.VerifyError, match="timeout_seconds states how long the state query"):
        verifyrestore.verify({"db_type": engine, "host": {}})


def test_an_oracle_or_postgresql_entry_states_its_step_limits_and_upgrade_writes_the_old_values():
    postgresql = {"restore_id": "ACME_PG_DRILL", "script": "s", "db_type": "postgresql", "server_id": "A"}
    oracle = {"restore_id": "ACME_ORA_DRILL", "script": "s", "db_type": "oracle", "server_id": "A"}
    imp = {**oracle, "oracle_restore_method": "imp"}
    sqlserver = {**oracle, "db_type": "sqlserver"}
    limits = {"restore_timeout_seconds", "recovery_timeout_seconds", "verify_timeout_seconds"}

    assert limits <= set(S.unstated(postgresql))
    assert limits - {"recovery_timeout_seconds"} <= set(S.unstated(oracle))
    assert "recovery_timeout_seconds" not in S.unstated(oracle), "RMAN replays no WAL"
    assert not limits & set(S.unstated(imp)), "an import states IMP_TIMEOUT_SECONDS and is not checked after"
    assert not limits & set(S.unstated(sqlserver)), "its RESTORE runs with no statement limit"
    S.state_record(postgresql)
    assert {name: postgresql[name] for name in limits} == {
        "restore_timeout_seconds": 7200, "recovery_timeout_seconds": 1800, "verify_timeout_seconds": 300}


def test_copying_the_wal_into_a_container_runs_on_the_steps_stated_limit(monkeypatch):
    """1.518 phase 4: the copy into a container ran under an hour of the module's own, and the swap under
    half an hour - whatever the entry's restore limit said. Both take the step's timeout_seconds now."""
    import dbabrain.common.restorestep.postgresql as pg

    limits: list[int] = []
    monkeypatch.setattr(pg, "_container_mounts", lambda *a, **k: [])
    monkeypatch.setattr(pg, "run", lambda host, command, **kw: limits.append(kw.get("timeout"))
                        or {"exit_code": 0, "stdout": "[]", "stderr": ""})
    request = {"db_type": "postgresql", "data_dir": "/var/lib/postgresql/data", "wal_dir": "/stage/wal",
               "host": {"runtime": "docker", "host": "192.0.2.7", "container": "pg"}}

    with pytest.raises(RestoreStepError, match="timeout_seconds states how long staging the WAL may run"):
        restore_step("log", request)
    restore_step("log", {**request, "timeout_seconds": 14400})
    assert 14400 in limits and 3600 not in limits
