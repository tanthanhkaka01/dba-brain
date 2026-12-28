"""A login a server refused is offered a stated number of times, then left alone until another password or name is stored for it.

`INSTANCE_STATUS` signs in every 30 seconds. With a password changed on the server and not here that is ten refused sign-ins in five
minutes, and Oracle's default profile locks an account at the tenth - for everything else that uses it too. The operator,
2026-12-26: *do it, but know exactly that it is a wrong password, do not take it for a server that cannot be reached, and do not slow
the metrics down*.

Each test runs whole passes over a store in SQLite, against a made-up server that counts the sign-ins it is asked for.
"""

from __future__ import annotations

import dataclasses

import pytest

from dbabrain.common import metric_batch, remote_exec
from dbabrain.db.metric_results import MetricResult
from dbabrain.lib import earlier_defaults, errors
from dbabrain.lib.config import DbaBrainConfig
from dbabrain.metrics import collector, definitions
from dbabrain.metrics.collector import collect_metrics
from dbabrain.metrics.models import MetricDefinition, MetricTarget
from dbabrain.metrics.storage import MetricStore

REFUSED = "Connection failed: oracle connect to 192.0.2.20:1521 failed: ORA-01017: invalid credential or not authorized; logon denied"
DOWN = "Connection failed: oracle connect to 192.0.2.20:1521 failed: ORA-12541: Cannot connect. No listener"


def _metric(code, *, gate=False, category="performance", kind="sql"):
    return MetricDefinition(metric_code=code, db_type="oracle", category=category, default_importance=5, active=True, collector_type=kind,
                            default_timeout=5, gates_the_batch=gate, connection_error_severity="CRITICAL" if gate else "WARNING")


class Server:
    """What answers: the password it takes, or a message for every sign-in - and how many it was asked for."""

    def __init__(self):
        self.password, self.says, self.sign_ins, self.scripts = "right", "", 0, 0
        self.by_login = {}


@pytest.fixture
def estate(monkeypatch, tmp_path):
    server = Server()
    stored = {"PW": "wrong"}
    target = MetricTarget(target_id="ACME-ORA/oracle/ORCL", server_id="ACME-ORA", ip="192.0.2.20", db_type="oracle", db_name="ORCL",
                          credential_name="c", platform="linux", connection_info={"major_version": 19},
                          credential={"username": "dba_mon", "password_ref": "PW"})
    held = {"target": target}

    def batch(*, target, planned, secrets):
        sql = [entry for entry in planned if entry[0].collector_type == "sql"]
        server.scripts += len(planned) - len(sql)
        said = ""
        if sql:
            server.sign_ins += 1
            said = server.says or ("" if secrets.get(target.credential["password_ref"]) == server.password else REFUSED)
            server.by_login[target.credential["username"]] = server.by_login.get(target.credential["username"], 0) + 1
        return [[_row(target, metric, said if metric.collector_type == "sql" else "")] for metric, _importance in planned]

    def _row(target, metric, said):
        return MetricResult(target_id=target.target_id, server_id=target.server_id, ip=target.ip, db_type=target.db_type, db_name=target.db_name,
                            metric_code=metric.metric_code, metric_item=None if said else "instance", metric_value=None if said else "OPEN",
                            metric_unit=None, status=metric.connection_error_severity if said else "OK", importance=5, message=said or "open",
                            collected_at=collector._format_utc(collector.datetime.now(collector.timezone.utc)), error_type="AUTH_FAILED" if said else None)

    metrics = [_metric("INSTANCE_STATUS", gate=True, category="availability"), _metric("QUERY_LONG_RUNNING"), _metric("OS_INFO", category="os", kind="cmd")]
    monkeypatch.setattr(collector, "load_metric_definitions", lambda *_, **__: list(metrics))
    monkeypatch.setattr(collector, "load_metric_importance_overrides", lambda *_, **__: [])
    monkeypatch.setattr(collector, "load_metric_targets", lambda **_: [held["target"], *held.get("more", [])])
    monkeypatch.setattr(collector.data_sources, "load_secret_text", lambda *_, **__: dict(stored))
    monkeypatch.setattr(collector, "load_max_parallel_servers", lambda *_, **__: 1)
    monkeypatch.setattr(collector, "_collect_metric_batch", batch)
    monkeypatch.setattr(collector, "_metric_supports_db_type", lambda *_, **__: True)
    monkeypatch.setattr(collector, "_metric_unsupported_reason", lambda *_, **__: "")
    config = DbaBrainConfig(log_dir=tmp_path / "logs", runtime_dir=tmp_path / "runtime", sqlite_path=tmp_path / "store.sqlite")

    def a_pass(**more):
        # Every metric is due at every pass: --force without a target asks for what is not due, and offers no refused login again.
        return collect_metrics(config=config, force=True, **more)

    a_pass.server, a_pass.stored, a_pass.held = server, stored, held
    a_pass.store = MetricStore.from_config(config)
    return a_pass


def _rows(estate):
    with estate.store.connect() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM refused_logins ORDER BY refused_login_id").fetchall()]


def _gate(estate):
    with estate.store.connect() as conn:
        return [dict(row) for row in conn.execute("SELECT status, message, metric_item FROM metric_results WHERE metric_code = 'INSTANCE_STATUS' "
                                                  "ORDER BY result_id").fetchall()]


def test_a_refused_password_is_offered_three_times_and_never_again(estate):
    for _ in range(12):
        estate()

    assert estate.server.sign_ins == 3, "the tenth would have locked the account"
    [row] = _rows(estate)
    assert (row["server_id"], row["login_name"], row["sign_ins"], row["ended_at"]) == ("ACME-ORA", "dba_mon", 3, None)
    assert "wrong" not in "|".join(str(value) for value in row.values())


def test_while_it_is_left_alone_the_server_still_says_critical_with_what_to_do(estate):
    for _ in range(6):
        estate()

    rows = _gate(estate)
    assert len(rows) == 6 and {row["status"] for row in rows} == {"CRITICAL"}, "as a server that is down does, at every pass: SLA and pages read on"
    said = rows[-1]["message"]
    assert said.startswith("Connection failed: not tried. The server refused the login dba_mon 3 time(s)")
    assert "its name or its password is wrong" in said and "collect --force --target-id ACME-ORA/oracle/ORCL" in said and "ORA-01017" in said
    assert rows[3]["message"] == said, "the same sentence each time: one alert, not one a pass"
    with estate.store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM metric_results WHERE metric_code = 'QUERY_LONG_RUNNING'").fetchone()["n"] == 0


def test_the_hosts_own_metrics_go_on(estate):
    for _ in range(6):
        estate()
    assert estate.server.scripts == 6


def test_another_stored_password_is_offered_at_once_and_ends_it(estate):
    for _ in range(5):
        estate()
    estate.stored["PW"] = "right"
    estate()

    assert estate.server.sign_ins == 3 + 2 and _gate(estate)[-1]["status"] == "OK", "signed in: once for each of its two batches"
    assert [row["ended_because"] for row in _rows(estate)] == ["another password is stored for this login"]


def test_another_wrong_password_is_counted_anew(estate):
    for _ in range(5):
        estate()
    estate.stored["PW"] = "wrong too"
    for _ in range(5):
        estate()
    assert estate.server.sign_ins == 6 and [(row["sign_ins"], row["ended_at"] is None) for row in _rows(estate)] == [(3, False), (3, True)]


def test_another_login_stored_for_the_server_is_offered(estate):
    for _ in range(5):
        estate()
    estate.held["target"] = dataclasses.replace(estate.held["target"], credential={"username": "dba_mon2", "password_ref": "PW"})
    estate()
    assert estate.server.sign_ins == 4 and {row["login_name"] for row in _rows(estate)} == {"dba_mon", "dba_mon2"}


def test_another_login_of_the_same_server_does_not_end_the_record(estate):
    """Two targets of one server, a login each: the second's ended the first's record, which was then offered for ever."""
    second = dataclasses.replace(estate.held["target"], target_id="ACME-ORA/oracle/PDB2", credential={"username": "pdb_mon", "password_ref": "PW2"})
    estate.held["more"] = [second]
    estate.stored["PW2"] = "wrong as well"
    for _ in range(9):
        estate()
    assert estate.server.by_login["dba_mon"] == 3
    assert [(row["login_name"], row["sign_ins"], row["ended_at"]) for row in _rows(estate)] == [("dba_mon", 3, None)]


@pytest.mark.parametrize("answer", [
    DOWN, "Connection failed: oracle connect failed: ORA-28000: The account is locked.", "Connection failed: ORA-01033: ORACLE initialization or shutdown in progress"])
def test_a_server_that_fails_for_another_reason_is_asked_at_every_pass(estate, answer):
    estate.server.says = answer
    for _ in range(8):
        estate()
    assert estate.server.sign_ins == 8 and _rows(estate) == []


def test_a_server_mended_on_its_own_side_before_the_third_is_signed_in_to_and_counted_from_nothing(estate):
    estate(), estate()
    estate.server.password = "wrong"          # the server's password was set back to the stored one
    estate()
    assert _gate(estate)[-1]["status"] == "OK" and [row["ended_because"] for row in _rows(estate)] == ["signed in"]


def test_a_person_who_names_the_target_has_it_offered_again(estate):
    for _ in range(5):
        estate()
    estate.server.password = "wrong"
    estate(target_id="ACME-ORA/oracle/ORCL")
    assert estate.server.sign_ins == 3 + 2 and _gate(estate)[-1]["status"] == "OK" and _rows(estate)[0]["ended_because"] == "signed in"
    estate()
    assert estate.server.sign_ins == 3 + 2 + 2


def test_a_node_that_does_not_state_the_number_offers_it_at_every_pass(estate, monkeypatch):
    monkeypatch.setattr(collector, "load_refused_login_sign_ins", lambda: None)
    for _ in range(5):
        estate()
    assert estate.server.sign_ins == 5 and _rows(estate) == []


def test_a_pass_over_logins_that_work_reads_the_table_once_and_looks_at_no_password(estate, monkeypatch):
    estate.stored["PW"] = "right"
    estate()
    reads = []
    real = MetricStore.open_refused_logins
    monkeypatch.setattr(MetricStore, "open_refused_logins", lambda self: reads.append(1) or real(self))
    monkeypatch.setattr("dbabrain.metrics.refused_logins.password_check", lambda *_, **__: pytest.fail("a password is compared"))
    monkeypatch.setattr("dbabrain.metrics.refused_logins.connection_block", lambda *_: pytest.fail("a login is resolved"))
    estate()
    assert reads == [1]


# -- the number, and the host's login ------------------------------------------------------------------------------------------ #
@pytest.mark.parametrize("value", [0, -1, "3", True])
def test_a_number_that_cannot_be_is_refused_by_name(tmp_path, value):
    path = tmp_path / "metric_definitions.json"
    path.write_text(__import__("json").dumps({"collection": {"refused_login_sign_ins": value}}), encoding="utf-8")
    with pytest.raises(errors.InvalidConfig, match="refused_login_sign_ins: Input should be"):
        definitions.load_refused_login_sign_ins(path)


def test_an_upgrade_writes_the_shipped_number_once_and_keeps_a_nodes_own():
    shipped = {"collection": {"refused_login_sign_ins": 3}}
    node = {"collection": {"batch_workers": 4}}
    assert len(earlier_defaults.state_refused_login_sign_ins(node, shipped)) == 1 and node["collection"]["refused_login_sign_ins"] == 3
    assert earlier_defaults.state_refused_login_sign_ins(node, shipped) == []
    own = {"collection": {"refused_login_sign_ins": 5}}
    assert earlier_defaults.state_refused_login_sign_ins(own, shipped) == [] and own["collection"]["refused_login_sign_ins"] == 5


@pytest.mark.parametrize("failure, asked", [(remote_exec.RemoteAuthError("Authentication failed."), 1), (remote_exec.RemoteConnectError("no route"), 3)])
def test_a_host_that_turned_the_login_away_is_not_offered_it_by_the_rest_of_the_batch(monkeypatch, failure, asked):
    """Some 25 scripts, each with a session of its own: a domain locks an account sooner than that."""
    sessions = []

    def run_script(*_args, **_more):
        sessions.append(1)
        raise failure

    monkeypatch.setattr(remote_exec, "run_script", run_script)
    item = {"id": "1", "kind": "script", "script": "x", "shell": "bash", "access": {"method": "ssh", "host": "192.0.2.30"}, "credential": {"username": "ops"}}
    answers = metric_batch.run({"target": {}, "secrets": {}, "items": [item, item, item]})["items"]
    assert len(sessions) == asked and [answer["error"]["message"] for answer in answers] == [str(failure)] * 3
    assert {answer["error"]["failure_phase"] for answer in answers} == {"connect"}
