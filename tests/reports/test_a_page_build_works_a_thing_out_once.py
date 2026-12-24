"""A build of the pages works each thing out once, and the pages are the ones it wrote before.

Proven whole outside this suite: the same store's rows replayed to the code before and after, 240 files of a build byte for
byte one. Here each saving is held to the answer it must give.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.db import backend
from dbabrain.lib import interval_rates, report_windows
from dbabrain.reports import backup_catalog_sections as sections
from dbabrain.reports import backup_restore_report, server_report, server_series
from dbabrain.sla import cli as sla_cli


# --------------------------------------------------------------------------- #
# The files a chain is read from
# --------------------------------------------------------------------------- #
def _file(file_id: int, file_type: str, at: str) -> dict:
    return {"file_id": file_id, "file_type": file_type, "ended_at": at, "server_id": "SRV"}


ROWS = [_file(1, "FULL", "2026-12-20T00:00:00Z"), _file(2, "LOG", "2026-12-21T00:00:00Z"),
        _file(3, "DIFF", "2026-12-21T00:00:00.500000Z"), _file(4, "LOG", "2026-12-21T00:00:01Z"),
        _file(5, "FULL", "2026-12-22T00:00:00Z")]


class _Catalog:
    def __init__(self) -> None:
        self.asked: list = []

    def chain_rows(self, server_id, *, levels, since=""):
        self.asked.append((server_id, levels, since))
        return [dict(row) for row in ROWS if server_id == "SRV"]

    def damaged_files(self):
        return ["the catalog's own answer"]


@pytest.mark.parametrize(("levels", "since", "files"), [
    (("full",), "", [1, 5]), (("diff", "log"), "", [2, 3, 4]), (("full", "diff", "log"), "", [1, 2, 3, 4, 5]),
    (("diff", "log"), "2026-12-21T00:00:00Z", [2, 3, 4]),
    # A moment of a whole second comes before the same second's fraction, though its text ends in a Z.
    (("diff", "log"), "2026-12-21T00:00:00.500000Z", [3, 4]), (("log",), "2026-12-21T00:00:02Z", []),
])
def test_a_servers_chain_rows_are_handed_out_of_one_read(levels, since, files):
    catalog = _Catalog()
    once = sections.ChainRowsOnce(catalog)
    for _ in range(3):
        assert [row["file_id"] for row in once.chain_rows("SRV", levels=levels, since=since)] == files
    assert catalog.asked == [("SRV", ("full", "diff", "log"), "")]
    assert once.chain_rows("OTHER", levels=levels, since=since) == [] and len(catalog.asked) == 2
    assert once.damaged_files() == ["the catalog's own answer"], "every other question goes to the catalog"


def test_what_one_reader_does_to_its_list_the_next_does_not_see():
    once = sections.ChainRowsOnce(_Catalog())
    once.chain_rows("SRV", levels=("full",)).clear()
    assert len(once.chain_rows("SRV", levels=("full",))) == 2


# --------------------------------------------------------------------------- #
# A sampled metric is judged across its items
# --------------------------------------------------------------------------- #
def _waits() -> dict:
    def wait(minute, item, status):
        return {"metric_code": "PERFORMANCE_WAIT_STATS", "metric_item": item, "metric_value": "1", "metric_unit": "seconds",
                "status": status, "message": "", "collected_at": f"2026-10-26T09:{minute:02d}:00+00:00"}
    held = {"CXCONSUMER": [wait(m, "CXCONSUMER", "OK") for m in range(0, 50, 10)], "PAGEIOLATCH_SH": [wait(55, "PAGEIOLATCH_SH", "WARNING")],
            "WRITELOG": [wait(55, "WRITELOG", "CRITICAL")]}
    return {item: SimpleNamespace(rows=lambda rows=rows: rows) for item, rows in held.items()}


def _entry(item: str, status: str) -> dict:
    return {"code": "PERFORMANCE_WAIT_STATS", "item": item, "status": status, "message": ""}


def test_a_metric_judged_across_its_items_is_judged_once_for_them_all(monkeypatch):
    judge, asked = report_windows.rejudge, []
    monkeypatch.setattr(report_windows, "rejudge", lambda *a, **k: asked.append(k["item"]) or judge(*a, **k))
    items, stated = _waits(), {"CXCONSUMER": "OK", "PAGEIOLATCH_SH": "WARNING", "WRITELOG": "CRITICAL"}

    alone = [_entry(item, status) for item, status in stated.items()]
    for entry in alone:
        server_series._apply_report_window(entry, items)
    assert len(asked) == 3
    asked.clear()

    together, per_code = [_entry(item, status) for item, status in stated.items()], {}
    for entry in together:
        server_series._apply_report_window(entry, items, per_code)
    assert asked == ["CXCONSUMER"]
    assert together == alone and [entry["status"] for entry in together] == ["OK", "OK", "OK"]


def test_a_metric_judged_by_the_item_is_judged_for_each(monkeypatch):
    def cpu(value, status):
        return [{"metric_code": "SYSTEM_CPU_MEMORY", "metric_item": "x", "metric_value": str(value), "metric_unit": "percent",
                 "status": status, "message": "", "collected_at": f"2026-10-26T09:{m:02d}:00+00:00"} for m in range(0, 60, 10)]

    rules = server_series.page_rules()
    code, item = next((rule["code"], (rule.get("items") or [""])[0]) for rule in rules["judged_metrics"] if rule["how"] == "held")
    items = {item: SimpleNamespace(rows=lambda: cpu(95, "CRITICAL"))}
    per_code: dict = {}
    entry = {"code": code, "item": item, "status": "OK", "message": ""}
    server_series._apply_report_window(entry, items, per_code)
    assert entry["status"] == "CRITICAL" and per_code == {}, "one item's hour is not another's"


# --------------------------------------------------------------------------- #
# A collector's words
# --------------------------------------------------------------------------- #
def test_the_fields_of_a_message_are_the_callers_own():
    """The words are read once for all the rows that carry them; a caller that adds to its fields adds to no other's."""
    message = "counters_since=2026-12-20, Source=DMV"
    mine = interval_rates.message_fields(message)
    mine["collected_at"] = "now"
    assert interval_rates.message_fields(message) == {"counters_since": "2026-12-20", "source": "DMV"}
    assert interval_rates.message_fields(None) == {}


# --------------------------------------------------------------------------- #
# The connection
# --------------------------------------------------------------------------- #
class _Stop(BaseException):
    pass


def _in_a_stretch(*_args, **_kwargs):
    raise _Stop(backend._KEPT.get() is not None)


def _said(call) -> bool:
    with pytest.raises(_Stop) as stopped:
        call()
    assert backend._KEPT.get() is None, "closed with it"
    return stopped.value.args[0]


def test_the_pages_of_a_build_are_read_over_one_connection(tmp_path, monkeypatch):
    monkeypatch.setattr("dbabrain.db.backup_catalog.BackupCatalogStore.initialize", _in_a_stretch)
    monkeypatch.setattr(server_report, "MetricStore", _in_a_stretch)
    store = {"sqlite_path": tmp_path / "store.sqlite", "output_dir": tmp_path, "stamp": "1", "snapshot_date": "x", "days": 7}
    assert _said(lambda: backup_restore_report.build_page(**store))
    assert _said(lambda: server_report.build_server_pages(**store, models=[], inventory_href="x"))


def test_an_sla_run_is_read_over_one_connection_and_stored_over_its_own(monkeypatch):
    config = SimpleNamespace(store="x", data_dir=None, runtime_dir=Path("."))
    monkeypatch.setattr(sla_cli, "load_sla_policies", lambda _path: [])
    monkeypatch.setattr(sla_cli, "load_sla_tiers", lambda _path: None)
    monkeypatch.setattr(sla_cli, "validate_sla_policies", _in_a_stretch)
    args = SimpleNamespace(policies="", window_end=None, no_store=False, web_dir=None)
    assert _said(lambda: sla_cli._run_validate(args, config, None))
    monkeypatch.setattr(sla_cli, "validate_sla_policies", lambda **_k: SimpleNamespace(
        status="", passed_count=0, at_risk_count=0, failed_count=0, burning_count=0, no_data_count=0))
    monkeypatch.setattr(sla_cli.SlaStore, "from_config", _in_a_stretch)
    assert _said(lambda: sla_cli._run_validate(args, config, None)) is False
    assert _said(lambda: sla_cli._maybe_publish_web(args, config, None))
