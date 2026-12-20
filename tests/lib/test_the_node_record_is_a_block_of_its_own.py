"""The node's own record is a block of db_instances.json beside the list, and nothing that reads the list sees it.

2.3 (item 2.3.0.1; the operator, 2026-12-17): a tool that reaches no server - the store, the target list - is granted
on ``server_id`` ``0``, *a record added into the instances file*, *naming the store's record, collecting nothing*. It
lives beside the ``db_instances`` list so that the readers of the list - metrics, reports, SLA, backup, restore, the
bot's server list - never meet it. Held here: the block is its declared model, the two records it names are real, its
id is no record's id, and the list's own loader returns exactly what it returned before the block existed.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from dbabrain.lib import data_sources
from dbabrain.lib import node_record as N


def _instance(server_id: str, db_type: str) -> dict:
    # A record switched off holds its model with the fields every engine states (as the instance-field tests write it).
    return {"server_id": server_id, "db_type": db_type, "ip": "192.0.2.9", "site": "LAB", "environment": "lab",
            "active": False}


LIST = [_instance("STORE-PG", "postgresql"), _instance("NODE-HOST", "host"), _instance("SQL-1", "sqlserver")]
BLOCK = {"server_id": "0", "store_server_id": "STORE-PG", "host_server_id": "NODE-HOST",
         "note": "this dbabrain node - only so a grant can name server_id 0"}


def _document(**block_changes):
    block = {**BLOCK, **block_changes}
    return {"db_instances": copy.deepcopy(LIST), "dbabrain_node": {k: v for k, v in block.items() if v is not None}}


def test_the_node_record_loads_and_names_its_store_and_host():
    record = N.parse_node_record(_document())
    assert record == N.NodeRecord(server_id="0", store_server_id="STORE-PG", host_server_id="NODE-HOST",
                                  note=BLOCK["note"])


def test_a_file_without_the_block_has_no_node_record():
    assert N.parse_node_record({"db_instances": LIST}) is None


def test_the_readers_of_the_list_never_see_the_node_record(tmp_path: Path):
    (tmp_path / "db_instances.json").write_text(json.dumps(_document()), encoding="utf-8")
    ids = [item["server_id"] for item in data_sources.load_db_instances(tmp_path)]
    assert ids == ["STORE-PG", "NODE-HOST", "SQL-1"]
    assert "0" not in {item["server_id"] for item in data_sources.load_inventory(tmp_path)}


@pytest.mark.parametrize("field", ["store_server_id", "host_server_id"])
def test_a_node_record_naming_an_unknown_record_is_refused(field):
    with pytest.raises(N.NodeRecordError, match=f"dbabrain_node.{field} 'NOWHERE' is no record"):
        N.parse_node_record(_document(**{field: "NOWHERE"}))


def test_the_node_id_on_a_record_of_the_list_is_refused():
    document = _document()
    document["db_instances"].append({"server_id": "0", "db_type": "sqlserver"})
    with pytest.raises(N.NodeRecordError, match="one id, one record"):
        N.parse_node_record(document)


def test_the_id_is_the_files_word_not_the_codes():
    # Nothing in the code knows "0": a node that states another id is read by it.
    assert N.parse_node_record(_document(server_id="node")).server_id == "node"


@pytest.mark.parametrize("change", [{"server_id": None}, {"note": None}, {"server_id": ""}, {"server_id": 0},
                                    {"extra": "x"}])
def test_a_node_record_that_breaks_its_model_is_refused(change):
    with pytest.raises(N.NodeRecordError):
        N.parse_node_record(_document(**change))


def test_no_module_names_the_node_id():
    # The id is data: no module of the package compares a server_id with the literal "0".
    root = Path(N.__file__).resolve().parents[1]
    offenders = [str(path.relative_to(root)) for path in root.rglob("*.py")
                 if 'server_id == "0"' in path.read_text(encoding="utf-8")
                 or "server_id == '0'" in path.read_text(encoding="utf-8")]
    assert offenders == []
