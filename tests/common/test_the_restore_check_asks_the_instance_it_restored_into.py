"""The verification must ask the SQL Server the restore wrote to, not a different one.

Found on 2026-09-19 by pointing the check at a real drill rather than at a fixture.

``ACME_SALES_TO_MSSQL_LAB_DOCKER`` restores into ``localhost,1453`` — the
container ``MSSQL_192_0_2_115_1453``. ``_verify_request`` built its target with ``"port": 1433``,
unconditionally, so the check connected to ``192.0.2.115:1433``: the container ``MSSQL_LAB``,
thirteen unrelated databases, none of them the drill's. Measured side by side that afternoon::

    port 1433   SALES_Stg  ABSENT      PAYROLL_Stg  ABSENT      ORDERS_Stg  ABSENT     -> 3 failed
    port 1453   SALES_Stg  ONLINE      PAYROLL_Stg  RESTORING   ORDERS_Stg  ONLINE     -> 1 failed

The right-hand line is the point twice over. ``PAYROLL_Stg`` was **stuck in RESTORING** — the single
state this whole verification exists to catch — and the check could not see it; and the two healthy
databases were being called broken. A reader given "SALES_Stg not present on the instance" goes to
look for a restore that never ran, which is the opposite of where the fault is.

So the port is read from the entry. A *named* instance has no port to give and is skipped with a
reason instead of guessed at, because guessing 1433 is how this happened.
"""

from __future__ import annotations

import pytest

from dbabrain.lib import sql_instance
from tests.conftest import ORACLE_MOUNTED, ORACLE_OPEN


SECRETS = {"MSSQL_LAB_1453_SA": "…"}


# --------------------------------------------------------------------------- #
# Reading the address
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("value", "port"), [
    ("localhost,1453", 1453),
    ("localhost", 1433),
    ("192.0.2.115,1433", 1433),
    ("tcp:host,1500", 1500),
    ("HOST\\INST,1600", 1600),
    ("", 1433),
])
def test_an_instance_string_gives_up_its_port(value, port):
    assert sql_instance.parse(value).port == port


def test_a_named_instance_has_no_port_to_give():
    address = sql_instance.parse("HOST\\SQLEXPRESS")

    assert address.port is None
    assert not address.has_port
    assert address.named_instance == "SQLEXPRESS"


# --------------------------------------------------------------------------- #
# The same question for the other two engines
# --------------------------------------------------------------------------- #
def test_oracle_is_told_which_instance_to_look_at(monkeypatch):
    """`sqlplus / as sysdba` takes whatever ORACLE_SID the shell carries. One container with one
    instance is right by accident; a host with two is not, and the check would answer for an
    instance nobody restored while labelling the row with the one they did. The restore step has
    always been given the SID — this one had not."""
    from dbabrain.common import verifyrestore

    seen = {}

    def fake_run(host, command, timeout):
        seen["command"] = command
        return {"stdout": ORACLE_OPEN, "exit_code": 0}

    monkeypatch.setattr(verifyrestore, "run", fake_run)
    answer = verifyrestore.verify({"timeout_seconds": 300, "db_type": "oracle", "host": {}, "oracle_sid": "LTR"})

    assert "ORACLE_SID=LTR sqlplus" in seen["command"]
    assert answer["databases"][0]["database_name"] == "LTR", "the row names what was actually asked"


def test_oracle_without_a_sid_behaves_exactly_as_before(monkeypatch):
    """A caller that cannot name one must not be given a guess."""
    from dbabrain.common import verifyrestore

    seen = {}
    monkeypatch.setattr(verifyrestore, "run",
                        lambda host, command, timeout: (seen.update(command=command)
                                                        or {"stdout": ORACLE_OPEN,
                                                            "exit_code": 0}))
    verifyrestore.verify({"timeout_seconds": 300, "db_type": "oracle", "host": {}})

    assert "ORACLE_SID=" not in seen["command"]


def test_postgres_is_told_which_cluster_when_the_job_names_one(monkeypatch):
    """psql with no -p takes the default cluster: right inside a container, wrong on a host with
    two."""
    from dbabrain.common import verifyrestore

    seen = {}
    monkeypatch.setattr(verifyrestore, "run",
                        lambda host, command, timeout: (seen.update(command=command)
                                                        or {"stdout": "{\"in_recovery\" : false, \"replay_paused\" : false, \"databases\" : 4}\n4", "exit_code": 0}))
    verifyrestore.verify({"timeout_seconds": 300, "db_type": "postgresql", "host": {}, "port": 5433})

    assert "-p 5433" in seen["command"]


def test_postgres_without_a_port_is_unchanged(monkeypatch):
    from dbabrain.common import verifyrestore

    seen = {}
    monkeypatch.setattr(verifyrestore, "run",
                        lambda host, command, timeout: (seen.update(command=command)
                                                        or {"stdout": "{\"in_recovery\" : false, \"replay_paused\" : false, \"databases\" : 4}\n4", "exit_code": 0}))
    verifyrestore.verify({"timeout_seconds": 300, "db_type": "postgresql", "host": {}})

    assert "-p " not in seen["command"]


def test_the_restore_plan_hands_the_check_what_it_hands_the_restore():
    """The wiring, not just the ability: a parameter the planner never passes is a parameter that
    does not exist. This is how the SQL Server port came to be 1433 for two releases."""
    import inspect

    from dbabrain.backup_restore import restore_by_id

    oracle = inspect.getsource(restore_by_id._plan_oracle)
    postgres = inspect.getsource(restore_by_id._plan_postgresql)

    assert '"oracle_sid": request["oracle_sid"]' in oracle
    # The target instance's port, as the rebuild is handed it (1.604).
    assert '"port": facts["port"]' in postgres
