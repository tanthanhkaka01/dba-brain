"""``read-store`` over MCP - read dbabrain's own runtime store (job runs, metrics, the backup catalog, SLA).

What a client may count on from this tool, held without a server: each operation runs its own command (store-schema,
store-query) with the fields it states; its description and every field say plainly what they are; its request and
its answer are held to their models; a wrong request is refused before anything runs; a node without a registration
certificate still answers it; and a node that switched it off neither lists nor runs it. What its command then does
on each engine is held by that command's own tests.
"""

from __future__ import annotations

from datetime import timedelta

import mcp_tool_case as H
import pytest

TOOL = "read-store"
#: A request each operation runs with.
REQUESTS = {'schema': {}, 'query': {'sql': 'SELECT job_code FROM job_runs'}}


@pytest.fixture
def node(tmp_path):
    """A node whose own store has its tables, as a store has once anything ran on it. Until 2026-12-23 these tests read a
    file of the tree itself, and passed by what other tests had made in it."""
    from dbabrain.db.store import DbaBrainStore

    made = H.make_node(tmp_path / "data")
    DbaBrainStore.from_config(made.config()).initialize()
    return made


@pytest.fixture
def commands(monkeypatch):
    return H.record_commands(monkeypatch)


def test_each_operation_runs_its_own_command_and_answers_success(node, commands):
    H.runs_each_operation(node, commands, TOOL, REQUESTS)


def test_it_says_plainly_what_it_does_and_what_each_field_is():
    H.says_plainly(TOOL)


def test_a_field_it_does_not_take_is_refused_naming_it(node, commands):
    H.refuses_an_unknown_field(node, commands, TOOL, REQUESTS)


def test_an_operation_it_does_not_have_is_refused(node, commands):
    H.refuses_an_operation_it_does_not_have(node, commands, TOOL)


@pytest.mark.real_key_gate
def test_without_a_registration_certificate_it_still_answers(node, commands):
    H.answers_without_a_certificate(node, commands, TOOL, REQUESTS)


def test_switched_off_on_the_node_it_is_neither_listed_nor_run(tmp_path, monkeypatch):
    H.refused_when_switched_off(tmp_path, monkeypatch, TOOL, REQUESTS)


class _Spans:
    """The store as PostgreSQL answers ``max(ended_at - started_at)``: an INTERVAL, which the driver gives as a
    ``timedelta``."""

    is_sqlite = False
    description = [("longest",)]

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def rollback(self):
        pass

    def execute(self, _sql, _parameters=()):
        return self

    execute_one = execute

    def fetchall(self):
        return []

    def fetchmany(self, _size):
        return [(timedelta(hours=1, minutes=2),)]


def test_a_time_span_is_answered_not_refused_after_the_query_ran(node, monkeypatch):
    from dbabrain.db import read_only_query

    real = read_only_query.store_query
    monkeypatch.setattr(read_only_query, "store_query", lambda _store, sql, **asked: real(_Spans(), sql, **asked))
    answer = H.call(node, TOOL, {"view": "query", "sql": "SELECT max(ended_at - started_at) AS longest FROM job_runs"})
    assert "error" not in answer, answer
    assert answer["rows"] == [["01:02:00"]]
