"""MySQL's collectors ask the tables their release has, and tell what they do not see (2.10.0.18, .22, .25).

Each was tried on MySQL 5.7, 8.0 and 8.4 and MariaDB 11.8 with the state made on purpose, the old file beside the new one:

* a session whose time zone is not the server's read a lock wait of 6 seconds as 25,206, and CRITICAL;
* from 8.0 on the blocking file failed whole: the table it read is gone;
* GRANT OPTION was looked for as a privilege, which it is not there, and the schema that holds every account was left out;
* nothing held the sessions to max_connections, read replication, or saw the server start.

What only a server answers is held here by the words of the files, and which file a release gets by the chooser itself.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dbabrain.lib.target_profile import version_matches
from dbabrain.metrics.definitions import load_metric_definitions

METRICS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics"
MYSQL = METRICS / "collectors" / "mysql"
CATALOGUE = METRICS / "catalogue" / "metric_definitions.json"
SERVER_NOW = "CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', 'SYSTEM')"


def _code(name: str) -> str:
    text = (MYSQL / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


def _file(code: str, major: int) -> str | None:
    """The file ``code`` runs on a MySQL of ``major`` - None where the catalogue says why there is none."""
    metric = next(item for item in load_metric_definitions(CATALOGUE) if item.metric_code == code)
    [variant] = [one for one in metric.variants if one.db_type == "mysql" and version_matches(one, major)]
    if variant.supported is False:
        assert variant.unsupported_reason, code
        return None
    return Path(variant.file).name


@pytest.mark.parametrize(("code", "on"), [
    # 10 and later is MariaDB, which dbabrain calls mysql too.
    ("LOCK_BLOCKING_SESSIONS", {5: "009_mysql_blocking_sessions.sql", 8: "009_mysql_blocking_sessions_8.sql",
                                9: "009_mysql_blocking_sessions_8.sql", 11: "009_mysql_blocking_sessions.sql"}),
    ("INSTANCE_RESTART", {5: None, 8: "057_mysql_instance_restart.sql", 9: "057_mysql_instance_restart.sql",
                          11: "057_mariadb_instance_restart.sql"}),
    ("AVAILABILITY_DATABASE_HEALTH", {5: None, 8: "056_mysql_replication_health.sql", 11: None}),
    ("DATABASE_FILE_INVENTORY", {5: None, 8: "058_mysql_database_files.sql", 11: None}),
])
def test_each_release_gets_one_file_or_one_reason(code, on):
    assert {major: _file(code, major) for major in on} == on


def test_the_table_8_took_away_is_read_before_8_and_on_mariadb_alone():
    assert "information_schema.innodb_lock_waits" in _code("009_mysql_blocking_sessions.sql")
    assert "innodb_lock_waits" not in _code("009_mysql_blocking_sessions_8.sql")


def test_the_waits_of_8_are_asked_by_the_transactions_that_wait_and_never_read_whole():
    """sys.innodb_lock_waits lists every row lock of the server to find them, and holds the others up meanwhile."""
    code = _code("009_mysql_blocking_sessions_8.sql")
    assert "SELECT STRAIGHT_JOIN DISTINCT" in code and "WHERE r.trx_state = 'LOCK WAIT'" in code
    assert code.index("information_schema.innodb_trx AS r") < code.index("performance_schema.data_lock_waits AS w")
    assert "data_locks" not in code and "sys." not in code


@pytest.mark.parametrize("path", [MYSQL / "009_mysql_blocking_sessions.sql", MYSQL / "009_mysql_blocking_sessions_8.sql",
                                  METRICS.parent / "common" / "session_trace.py", METRICS.parent / "common" / "sqlserver_emergency.py"],
                         ids=lambda path: path.name)
def test_an_innodb_time_is_held_to_now_in_the_servers_own_zone(path):
    text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
    taken = re.findall(r"TIMESTAMPDIFF\(SECOND, \w+\.trx_\w+, (.*?)\)(?=[ ,)]|$)", text, re.M)
    assert taken and all(now.startswith("CONVERT_TZ(UTC_TIMESTAMP(") for now in taken), taken


def test_the_sessions_are_held_to_the_limit_and_a_login_that_sees_its_own_alone_judges_nothing():
    code = _code("003_mysql_connections.sql")
    assert "WHEN g.sees_all = 0 THEN 'LOGGING'" in code and "this login has no PROCESS" in code
    assert code.index("WHEN g.sees_all = 0 THEN 'LOGGING'") < code.index("c.clients >= @@global.max_connections * p.critical_pct")
    assert "NOT IN ('system user', 'event_scheduler')" in code, "the server's own threads take no connection"


def test_the_right_to_give_rights_on_is_read_where_it_stands_and_the_accounts_own_schema_is_listed():
    code = _code("050_mysql_user_permissions.sql")
    assert "'GRANT OPTION'," not in code and code.count("OR up.IS_GRANTABLE = 'YES') > 0") == 2
    assert "NOT IN ('sys', 'performance_schema', 'information_schema')" in code
    assert "sp.TABLE_SCHEMA = 'mysql' AND SUM(sp.PRIVILEGE_TYPE IN ('INSERT','UPDATE','DELETE'" in code


def test_a_replica_that_stopped_on_an_error_is_critical_and_one_a_person_stopped_a_warning():
    code = _code("056_mysql_replication_health.sql")
    assert "WHEN r.state = 'OFF' AND r.error_number <> 0 THEN 'CRITICAL' ELSE 'WARNING' END" in code
    assert "WHEN a.state <> 'ON' AND a.error_number <> 0 THEN 'CRITICAL' WHEN a.state <> 'ON' THEN 'WARNING'" in code
    assert "CASE m.MEMBER_STATE WHEN 'ONLINE' THEN 'OK' WHEN 'RECOVERING' THEN 'WARNING' ELSE 'CRITICAL' END" in code
    assert "'NOT_CONFIGURED'" in code, "a server of its own answers a row"


@pytest.mark.parametrize("name", ["057_mysql_instance_restart.sql", "057_mariadb_instance_restart.sql"])
def test_the_start_is_one_second_at_every_read(name):
    """Told once by its item: 14 reads of each server gave one. NOW() less the uptime would move with the clock's fraction."""
    code = _code(name)
    assert "TIMESTAMPADD(SECOND, UNIX_TIMESTAMP() - CAST(g.VARIABLE_VALUE AS SIGNED), '1970-01-01 00:00:00')" in code


@pytest.mark.parametrize("path", sorted(MYSQL.glob("*.sql")), ids=lambda path: path.name)
def test_a_mysql_collector_is_one_statement_that_only_reads(path):
    code = re.sub(r"'[^']*'", "''", _code(path.name)).strip().rstrip(";")
    assert ";" not in code
    assert re.match(r"(SELECT|WITH)\b", code) and not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|SET|KILL)\b", code)
