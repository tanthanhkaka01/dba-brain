"""A SQL Server collector that can see a session's connection names the address it came from.

``host=`` is whatever the client says it is - an application can send any name or none - and
``client_ip=`` (``sys.dm_exec_connections.client_net_address``) is where SQL Server actually saw the
connection come from. 0.25.0 added it to every collector that joins the view, and left the SQL Server
2008 R2 variants as they were. After the upgrade on 2026-09-30, 144 of the 214 per-session rows of
``LOCK_SLEEPING_OPEN_TRANSACTION`` named no address - every one of them from the two 2008 R2
servers (0.26.0 §1.71). The view exists there too.

The rule, for both folders: a collector that joins ``sys.dm_exec_connections`` in live SQL says
``client_ip=``. A join that is only in a commented-out draft does not count.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

COLLECTORS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "sqlserver"


def _live_sql(path: Path) -> str:
    return "\n".join(line.split("--", 1)[0] for line in path.read_text(encoding="utf-8").splitlines())


def _joining_collectors() -> list[Path]:
    # One that joins it, to say of whom a session is: 126 counts the connections that are encrypted and names no session.
    return sorted(p for p in COLLECTORS.rglob("*.sql") if re.search(r"JOIN\s+sys\.dm_exec_connections", _live_sql(p)))


def test_the_2008r2_sleeping_transaction_collector_is_one_of_them():
    assert COLLECTORS / "legacy_2008r2" / "024_sqlserver_sleeping_open_transaction.sql" in _joining_collectors()


def test_the_2008r2_blocking_collector_names_the_head_blocker_and_so_is_one_of_them():
    """Until 0.26.0 the 2008 R2 `009` counted blocked sessions per database: it joined no connection,
    so the rule below never asked it for an address, and its alert named no session to deal with."""
    path = COLLECTORS / "legacy_2008r2" / "009_sqlserver_blocking_sessions.sql"
    assert path in _joining_collectors()
    assert "'Head blocker. '" in _live_sql(path)


@pytest.mark.parametrize("path", _joining_collectors(), ids=lambda p: str(p.relative_to(COLLECTORS)))
def test_a_collector_that_joins_the_connection_names_the_client_address(path):
    assert "client_ip=" in _live_sql(path)


def _naming_collectors() -> list[Path]:
    # `host=` as a key of its own: `off_host=` (055, where a database's backups are kept) names no
    # client, and read as a substring it asked the file-placement collector for a client address.
    return sorted(p for p in COLLECTORS.rglob("*.sql") if re.search(r"(?<![\w])host=", _live_sql(p)))


@pytest.mark.parametrize("path", _naming_collectors(), ids=lambda p: str(p.relative_to(COLLECTORS)))
def test_a_collector_that_names_the_client_host_names_its_address_too(path):
    """The rule above keys on the join, and so missed the collectors that had none: the long-running
    (004) and long-waiting (026) requests had their join only in a commented-out draft, and a
    QUERY_LONG_RUNNING alert on 2026-10-01 named `host=hrms-backend` and no address (0.26.0 §1.75).
    A message that says which host the client claims to be says where it actually connected from."""
    assert "client_ip=" in _live_sql(path)
