"""A request an app or MCP finished from this node's inventory still names its machine by server_id (2.2, 1.640).

``server_id`` is the only key for a machine (rules R21). An app, or MCP, names a server by it, and
``request_fill.fill_request`` adds the login (``access``, ``connection``) and keeps the key beside it - the label of the
answer. The code of every such command reads ``target`` or ``server_id``; the strict request models of 1.635 declared
``target`` alone on most of them, and on the worker (2.89.86, 2026-12-16) a ``run-cmd`` naming its host by
``server_id`` was refused for a field nobody declared. Every command ``fill_request`` finishes takes it now.
"""

from __future__ import annotations

import pytest

from conftest import whole

from dbabrain.lib import model_rules, models
from dbabrain.lib.data_sources import request_fill

#: The one filler that consumes the key: metric-batch's turns server_id into its target object and drops it
#: (request_fill._metric_batch), so the command never sees one - and its model does not take one.
CONSUMED = {"metric-batch"}
FILLED = sorted(command for command in request_fill.FILLS if command not in CONSUMED
                and "target" in model_rules.model_of(models.COMMAND_REQUESTS[command]).model_fields)


@pytest.mark.parametrize("command", FILLED)
def test_a_command_finished_from_the_inventory_takes_its_server_id(command):
    found = model_rules.problems(models.COMMAND_REQUESTS[command], {"server_id": "ACME-192-0-2-115-HOST"})

    assert not [item for item in found if item["field"].split(".")[0] == "server_id"], found


def test_run_cmd_by_server_id_alone_is_a_request_its_model_holds():
    """The worker's case: a host named by its key, the login stated, one command."""
    request = {"server_id": "ACME-192-0-2-115-HOST", "command": "hostname", "confirm": True,
               "access": {"method": "ssh", "host": "192.0.2.115", "username": "dev", "password": "p"}}

    assert model_rules.problems("input_run_cmd", request) == []


def test_a_field_nobody_declared_is_still_refused():
    found = model_rules.problems("input_run_cmd", {"server_id": "X", "command": "hostname", "hostname": "X"})

    assert [item["field"] for item in found] == ["hostname"]


def test_every_request_mcp_offers_a_server_id_in_is_a_request_whose_model_takes_one():
    """MCP's schema leads with server_id where the node fills the login; the model behind it must take what the
    schema offers, or the first call the schema invites is refused (run-cmd on the worker, 2026-12-16)."""
    from dbabrain.lib import mcp_tools as M

    # Each operation's own request (2.7.0.27): the model MCP holds a call to before anything runs.
    offered = {operation.command for name, tool in M.TOOLS.items() if tool.kind != "store"
               for value, operation in tool.operations.items()
               if operation.command not in M.ENTRY_COMMANDS
               and "server_id" in model_rules.model_of(
                   models.MCP_REQUESTS[M.operation_key(name, value)]).model_fields}
    refused = sorted(command for command in offered - CONSUMED
                     if "server_id" not in model_rules.model_of(
                         models.COMMAND_REQUESTS["run-sql" if command == M.SQL_WRITE_TOOL else command]).model_fields)

    assert offered and refused == []


def _inventory(tmp_path):
    import json

    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [whole("db_instance", {
        "server_id": "X", "ip": "10.0.0.9", "port": 1433, "db_type": "sqlserver", "platform": "linux",
        "instance_name": "MSSQLSERVER", "active": True})]}), encoding="utf-8")
    return tmp_path


def test_metric_batch_never_hands_its_command_a_server_id(tmp_path):
    """The reason CONSUMED holds it: what the command gets is the target object, not the key."""
    filled = request_fill.fill_request("metric-batch", {"server_id": "X", "items": []}, secrets={},
                                       data_dir=_inventory(tmp_path))

    assert "server_id" not in filled and filled["target"] == {"target_id": "X"}


def test_metric_batch_names_a_server_the_inventory_holds(tmp_path):
    """Until 2.7.0.23 a batch of local items under a server_id no target has ran, its results filed under it."""
    with pytest.raises(request_fill.RequestFillError):
        request_fill.fill_request("metric-batch", {"server_id": "NOWHERE", "items": [{"id": "A", "kind": "local"}]},
                                  secrets={}, data_dir=_inventory(tmp_path))


def test_metric_batch_left_without_its_items_is_not_given_an_empty_list(tmp_path):
    """Its items are required: filled as [] the request passed its check and ran nothing."""
    filled = request_fill.fill_request("metric-batch", {"server_id": "X"}, secrets={}, data_dir=_inventory(tmp_path))

    assert "items" not in filled
