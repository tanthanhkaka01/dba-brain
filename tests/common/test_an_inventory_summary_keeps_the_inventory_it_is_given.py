"""``inventory-summary`` with an overlay writes the merged inventory, not a number.

The two documents stood in each other's place, and what the merge returns - how many servers it touched - was written over
the file: the inventory became ``1`` (W-06 of the review of 2026-12-25). Its ``date`` became the start of a file's name as it
was, so a page could be written outside ``output_dir``.
"""

import json

import pytest

from dbabrain.common import cli
from dbabrain.lib import inventory_render


@pytest.fixture
def estate(tmp_path):
    (tmp_path / "inventory.json").write_text(json.dumps({"servers": [
        {"server_id": "SQL-A", "ip": "192.0.2.10", "note": "ours"}, {"server_id": "SQL-B", "ip": "192.0.2.11"}]}), encoding="utf-8")
    block = inventory_render.HEALTH_BLOCKS[0]
    (tmp_path / "overlay.json").write_text(json.dumps({"servers": [{"server_id": "SQL-A", "ip": "192.0.2.10", block: {"seen": 1}}]}),
                                           encoding="utf-8")
    return tmp_path


def _run(estate, capsys, **fields):
    code = cli.main(["inventory-summary", json.dumps({"inventory": str(estate / "inventory.json"), "output_dir": str(estate / "out"),
                                                      **fields})])
    return code, json.loads(capsys.readouterr().out)


def test_the_overlay_goes_into_the_inventory_and_every_server_stays(estate, capsys):
    code, answer = _run(estate, capsys, overlay=str(estate / "overlay.json"), date="20261225")

    assert code == 0, answer
    after = json.loads((estate / "inventory.json").read_text(encoding="utf-8"))
    assert [server["server_id"] for server in after["servers"]] == ["SQL-A", "SQL-B"]
    assert after["servers"][0][inventory_render.HEALTH_BLOCKS[0]] == {"seen": 1} and after["servers"][0]["note"] == "ours"
    assert (estate / "out" / "20261225_database-inventory-summary.md").is_file()


def test_with_no_overlay_the_inventory_is_not_written(estate, capsys):
    before = (estate / "inventory.json").read_bytes()

    code, _answer = _run(estate, capsys, date="20261225_101500")

    assert code == 0 and (estate / "inventory.json").read_bytes() == before


@pytest.mark.parametrize("date", ["../../x", "2026-12-25", "20261225/../x", "20261225_"])
def test_a_date_that_is_no_stamp_is_refused_and_nothing_is_written(estate, capsys, date):
    before = (estate / "inventory.json").read_bytes()

    code, answer = _run(estate, capsys, overlay=str(estate / "overlay.json"), date=date)

    assert code == 1 and answer["error_kind"] == "request"
    assert not (estate / "out").exists() and (estate / "inventory.json").read_bytes() == before
