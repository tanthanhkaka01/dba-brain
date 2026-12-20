"""A PostgreSQL cluster's recovery state is the object the reference declares, as the server built it (2.2, 1.614).

The operator, 2026-12-15: *JSON in, JSON out, declared in shared_config_objects.json - every function, every
step*. A bare ``f`` / ``t`` read off psql's text failed when a collation WARNING printed first; the query now
answers ``output_postgresql_recovery`` with json_build_object, and the reader takes it only when it matches
that declaration - booleans stay booleans, a count stays a number.
"""
from __future__ import annotations

import json

import pytest

from dbabrain.lib import pg_recovery, shared_objects


def test_the_answer_is_declared_in_the_reference():
    fields = {f["field"]: f for f in shared_objects.describe(pg_recovery.OBJECT)["fields"]}
    assert {name: f["type"] for name, f in fields.items()} == {
        "in_recovery": "boolean", "replay_paused": "boolean", "databases": "integer", "server_warning": "string"}
    assert all(fields[name]["required"] for name in ("in_recovery", "replay_paused", "databases"))


def test_the_query_names_every_field_it_builds():
    for name in ("in_recovery", "replay_paused", "databases"):
        assert f"'{name}'" in pg_recovery.SQL


def test_the_servers_object_is_returned_with_its_types_untouched():
    # psql prints json_build_object's text with spaces around the colons; the warning goes to stderr.
    answer = pg_recovery.answered({
        "stdout": '{"in_recovery" : false, "replay_paused" : false, "databases" : 3}\n',
        "stderr": 'WARNING:  database "postgres" has a collation version mismatch\n'})

    assert answer["in_recovery"] is False and answer["replay_paused"] is False and answer["databases"] == 3
    assert "collation version mismatch" in answer["server_warning"]
    assert not pg_recovery.problems(answer)


@pytest.mark.parametrize("stdout", [
    "f",                                                            # the bare letter of before 2.2
    '{"in_recovery" : "f", "replay_paused" : false, "databases" : 3}',  # a string where a boolean is declared
    '{"in_recovery" : false, "databases" : 3}',                     # a required field missing
    json.dumps({"in_recovery": False, "replay_paused": False, "databases": 3, "extra": 1}),  # an undeclared one
])
def test_anything_that_is_not_the_declared_object_is_no_answer(stdout):
    assert pg_recovery.answered({"stdout": stdout, "stderr": ""}) is None
