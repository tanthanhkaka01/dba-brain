"""The report folder keeps its dated files for `dated_pages_retention_seconds`, and nothing else leaves it.

Every build wrote a fleet page and a health overlay of its own and every day a copy of each page, and nothing ever took one
away: 24 GB in four months on one node. How long is the operator's word, in seconds, in `reports_config.json`; without it
all of them stay. What is removed is what the tool itself wrote and dated, past the limit by its name and by its own time -
never the newest of a name, which a link without a date opens, and never a file somebody else put there.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from dbabrain.db import lockdown_store
from dbabrain.lib import data_sources, errors, report_archive
from dbabrain.reports import dated_files, inventory_summary

NOW = datetime(2026, 7, 1, 12, 0, 0)
KEEP = 180 * 86400

OLD = ["20260101_database-inventory.json", "20251231_101500_database-inventory.json", "20251231_101500_database-inventory-report.html",
       "20251231_101500_database-inventory-report.md", "20251231_101500_database-inventory-summary.md", "20251231_sla.html",
       "20251231_server-metrics_acme-192-0-2-10.json", "20251231_index-usage_acme-192-0-2-10.html", "20251231_server-metrics.html",
       "20251231_backup-restore-logs_acme-192-0-2-10.json", "20251231_backup-restore.html", "20251231_backup.html",
       "20251231_restore.html", "20251231_index-usage.html"]
NOT_OURS = ["20251231_notes.html", "20251231_sla.xlsx", "sla.html", "database-inventory.json", "20251399_sla.html", "2025_sla.html",
            "20251231_sla.html.bak", "index-usage.made-of", "20251231-sla.html"]


def _put(folder, name, *, written: datetime):
    path = folder / name
    path.write_text("x" * 10, encoding="utf-8")
    os.utime(path, (written.timestamp(), written.timestamp()))
    return path


def _newer(name: str) -> str:
    return "20260630_" + (name.split("_", 2)[2] if name[9:15].isdigit() else name.split("_", 1)[1])


@pytest.fixture()
def folder(tmp_path):
    long_ago = NOW - timedelta(days=200)
    for name in OLD:
        _put(tmp_path, name, written=long_ago)
        _put(tmp_path, _newer(name), written=NOW - timedelta(days=1))
    for name in NOT_OURS:
        _put(tmp_path, name, written=long_ago)
        # A newer one beside it, so that what keeps the old one is that it is not the tool's, not that it is the newest.
        _put(tmp_path, "20260630" + name[8:] if name[:8].isdigit() else f"20260630_{name}.other", written=NOW)
    (tmp_path / "20251231_backup").mkdir()
    return tmp_path


def _past(folder, keep=KEEP):
    return {path.name for path in report_archive.past_retention(folder, keep_seconds=keep, now=NOW)}


def test_what_the_tool_dated_and_is_past_the_limit_is_named_and_nothing_else(folder):
    assert _past(folder) == set(OLD)


def test_the_newest_of_a_name_stays_whatever_its_age(tmp_path):
    for day in ("20250101", "20250102"):
        _put(tmp_path, f"{day}_server-metrics_retired-192-0-2-9.json", written=datetime(2025, 1, 2))

    assert _past(tmp_path) == {"20250101_server-metrics_retired-192-0-2-9.json"}


def test_the_limit_is_counted_to_the_second_from_the_end_of_a_day(tmp_path):
    long_ago = datetime(2025, 1, 1)
    for name in ("20260102_120000_database-inventory.json", "20260102_115959_database-inventory.json", "20260102_sla.html",
                 "20260101_sla.html", "20260630_sla.html", "20260630_120000_database-inventory.json"):
        _put(tmp_path, name, written=long_ago)

    assert _past(tmp_path) == {"20260102_115959_database-inventory.json", "20260101_sla.html"}


def test_a_past_day_built_again_is_as_young_as_its_build(tmp_path):
    _put(tmp_path, "20251231_sla.html", written=NOW - timedelta(days=3))
    _put(tmp_path, "20260630_sla.html", written=NOW)

    assert _past(tmp_path) == set()


@pytest.mark.parametrize("stated, read", [({}, None), ({"dated_pages_retention_seconds": None}, None),
                                          ({"dated_pages_retention_seconds": 15552000}, 15552000)])
def test_the_limit_is_the_nodes_own_word(tmp_path, stated, read):
    (tmp_path / "reports_config.json").write_text(json.dumps({"reports": [], **stated}), encoding="utf-8")

    assert data_sources.dated_pages_retention_seconds(tmp_path) == read


@pytest.mark.parametrize("stated", [0, -1, 180, 86399, "15552000", True, 1.5, {"default": 1}])
def test_a_limit_that_is_no_number_of_seconds_of_a_day_or_more_is_refused(tmp_path, stated):
    """180 is what somebody writes who thinks in days: three minutes would have emptied the folder."""
    (tmp_path / "reports_config.json").write_text(json.dumps({"reports": [], "dated_pages_retention_seconds": stated}), encoding="utf-8")

    with pytest.raises(errors.InvalidConfig, match="reports_config.json.* - dated_pages_retention_seconds: "):
        data_sources.dated_pages_retention_seconds(tmp_path)


@pytest.fixture()
def node(folder, monkeypatch):
    data = folder / "node_data"
    data.mkdir()
    monkeypatch.setattr(dated_files, "display_now", lambda: NOW)
    monkeypatch.setattr(lockdown_store, "refuse_if_locked", lambda _config, _action: None)

    def state(**settings):
        (data / "reports_config.json").write_text(json.dumps({"reports": [], **settings}), encoding="utf-8")
        return dated_files.remove_old(folder, config=SimpleNamespace(), data_dir=data)

    return SimpleNamespace(folder=folder, remove=state, names=lambda: {path.name for path in folder.iterdir()})


def test_the_old_files_go_and_the_answer_says_how_many_and_how_much(node):
    before = node.names()

    said = node.remove(dated_pages_retention_seconds=KEEP)

    assert said == {"removed": len(OLD), "removed_bytes": 10 * len(OLD), "kept_seconds": KEEP}
    assert before - node.names() == set(OLD)


def test_nothing_goes_where_no_limit_is_stated(node):
    before = node.names()

    assert node.remove()["removed"] == 0 and node.names() == before


def test_nothing_goes_while_a_lockdown_is_on(node, monkeypatch):
    def locked(_config, action):
        raise lockdown_store.Locked(f"{action} is refused: a lockdown is on")

    monkeypatch.setattr(lockdown_store, "refuse_if_locked", locked)
    before = node.names()

    said = node.remove(dated_pages_retention_seconds=KEEP)

    assert said["removed"] == 0 and said["past_it"] == len(OLD) and "a lockdown is on" in said["reason"]
    assert node.names() == before


@pytest.mark.parametrize("named_by_hand", [False, True], ids=["the node's own folder", "a folder named by hand"])
def test_the_scheduled_build_does_it_in_its_own_folder_after_its_pages(tmp_path, monkeypatch, named_by_hand):
    from dbabrain.reports import index_report, inventory_report

    folder = tmp_path / "reports"
    folder.mkdir()
    (folder / "database-inventory.json").write_text(json.dumps({"servers": []}), encoding="utf-8")
    overlay = folder / "overlay.json"
    overlay.write_text("{}", encoding="utf-8")
    steps: list[str] = []
    monkeypatch.setattr(inventory_summary, "build_inventory_health", lambda **_kw: {"file": str(overlay)})
    monkeypatch.setattr(inventory_summary, "load_inventory", lambda *_a: [])
    monkeypatch.setattr(inventory_summary, "build_inventory_summary", lambda **_kw: {})
    monkeypatch.setattr(index_report, "create_index_reports", lambda **_kw: steps.append("index pages") or {})
    monkeypatch.setattr(inventory_report, "build_inventory_report", lambda **_kw: steps.append("pages") or {})
    monkeypatch.setattr(dated_files, "remove_old",
                        lambda where, *, config: steps.append(f"old files of {where.name}") or {"removed": 0})

    inventory_summary.build_inventory_workflow(sqlite_path=tmp_path / "s.sqlite", config=SimpleNamespace(runtime_dir=tmp_path),
                                               beauty=1, output_dir=folder if named_by_hand else None)

    assert steps == ["index pages", "pages", *([] if named_by_hand else ["old files of reports"])]
