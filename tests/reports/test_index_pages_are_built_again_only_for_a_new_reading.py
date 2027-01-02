"""The index pages are built when there is a new reading to show, not every half hour over the one of last night.

The metric is read once a night. The pass that publishes the pages comes 48 times a day, and each time it read a quarter of a
million rows and wrote a hundred megabytes: the same pages. It asks first now what they were made of.

A page that stays must be one a build would write again as it is, so each thing a page shows is changed here once: a reading, a
reading that was still being written, the menu around it, the version, the day whose copy is missing, a page somebody removed,
a build that stopped half way.
"""

from __future__ import annotations

import datetime as dt
import inspect

import pytest
from conftest import metric_run

from dbabrain.db import DbaBrainStore, lockdown_store
from dbabrain.db.metric_results import MetricResult
from dbabrain.db.metric_store import MetricStore
from dbabrain.db.report_declaration import ReportPagesStore
from dbabrain.lib import version
from dbabrain.reports import index_report, inventory_summary

UTC = dt.timezone.utc


class Node:
    def __init__(self, folder) -> None:
        self.path, self.out = folder / "store.sqlite", folder / "reports"
        DbaBrainStore(self.path).initialize()
        self.metrics, self.runs = MetricStore(self.path), 0

    def collect(self, server: str, *names: str, at: str = "", summary: bool = True) -> str:
        at = at or dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = [("index_usage :: summary", "summary", f"indexes_total={len(names)}, used=1, uptime_days=90")] if summary else []
        rows += [(f"APP.dbo.T.{name}", "user_updates", "USED: type_desc=NONCLUSTERED, user_seeks=5") for name in names]
        self.runs += 1
        self.metrics.insert_results(run_id=metric_run(self.metrics, self.runs), results=[MetricResult(
            target_id=f"{server}/sqlserver/APP", server_id=server, ip="192.0.2.1", db_type="sqlserver", db_name="APP",
            metric_code="MAINTENANCE_INDEX_USAGE", metric_item=item, metric_value="0", metric_unit=unit, status="OK", importance=1,
            message=message, collected_at=at) for item, unit, message in rows])
        return at

    def publish(self, **options) -> dict:
        """One scheduled pass."""
        return index_report.create_index_reports(sqlite_path=self.path, output_dir=self.out,
                                                 **{"when_changed": True, **options})

    def page(self, server: str) -> str:
        return (self.out / index_report.html_file_name(server)).read_text(encoding="utf-8")


@pytest.fixture
def node(tmp_path):
    node = Node(tmp_path)
    yesterday = (dt.datetime.now(UTC) - dt.timedelta(hours=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for server in ("ACME-1", "ACME-2"):
        node.collect(server, "IX_one", at=yesterday)
    assert node.publish()["published"] == 2
    return node


def test_a_pass_over_the_same_readings_reads_no_row_and_writes_no_page(node, monkeypatch):
    written = {path.name: path.stat().st_mtime_ns for path in node.out.iterdir()}
    monkeypatch.setattr(index_report, "collect_index_rows", lambda *_a, **_k: pytest.fail("the rows were read again"))
    answer = node.publish()
    assert answer["published"] == 0 and answer["unchanged"] and answer["skipped"][0]["reason"]
    assert {path.name: path.stat().st_mtime_ns for path in node.out.iterdir()} == written


def test_a_new_reading_of_one_server_is_on_the_pages_at_the_next_pass(node):
    node.collect("ACME-2", "IX_one", "IX_two")
    assert node.publish()["published"] == 2, "every page: each one's picker says how the others stand"
    assert "IX_two" in node.page("ACME-2")
    assert node.publish()["published"] == 0


def test_a_reading_still_being_written_is_not_taken_for_the_whole(node):
    """The same moment, more rows: a collection of 70,000 indexes is not stored in one instant."""
    at = node.collect("ACME-1", "IX_one")
    node.publish()
    node.collect("ACME-1", "IX_later", at=at, summary=False)
    assert node.publish()["published"] == 2 and "IX_later" in node.page("ACME-1")


def test_a_server_that_leaves_the_window_leaves_the_list_at_the_next_pass(node):
    with node.metrics.connect() as conn:
        conn.execute("UPDATE metric_results SET collected_at = '2026-01-01T00:00:00Z' WHERE server_id = 'ACME-2'")
    assert node.publish()["published"] == 1
    assert "Not collected any more" in (node.out / index_report.INDEX_PAGE).read_text(encoding="utf-8")


@pytest.mark.parametrize("changed", ["version", "lockdown", "sibling", "order", "block"])
def test_what_stands_around_the_reading_is_part_of_the_page(node, monkeypatch, changed):
    options = {}
    if changed == "version":
        monkeypatch.setattr(version, "__version__", "99.0.0")
    elif changed == "lockdown":
        monkeypatch.setattr(lockdown_store, "page_notice", lambda: "LOCKDOWN 3 is on")
    elif changed == "sibling":
        (node.out / "sla.html").write_text("published since", encoding="utf-8")
    elif changed == "block":
        lockdown_store.watch_for_pages(node.path)
        ReportPagesStore(node.path).set_block(page="index_usage", block="all_indexes", number=2.5, by="dba")
    else:
        options["order"] = ["ACME-2", "ACME-1"]
    assert node.publish(**options)["published"] == 2
    assert node.publish(**options)["published"] == 0


@pytest.mark.parametrize("dated", [False, True])
def test_a_page_that_is_gone_is_built_again(node, dated):
    page = index_report.html_file_name("ACME-1")
    [gone] = [path for path in node.out.iterdir() if path.name.endswith(page) and (path.name != page) == dated]
    gone.unlink()
    assert node.publish()["published"] == 2 and gone.is_file()


def test_each_day_has_its_own_copy(node, monkeypatch):
    tomorrow = dt.datetime.now(UTC) + dt.timedelta(days=1)
    monkeypatch.setattr(index_report, "display_now", lambda: tomorrow)
    assert node.publish()["published"] == 2
    assert (node.out / f"{tomorrow:%Y%m%d}_{index_report.html_file_name('ACME-1')}").is_file()


def test_a_build_that_stopped_half_way_leaves_nothing_standing(node, monkeypatch):
    node.collect("ACME-1", "IX_new")
    write = index_report.write_index_report_html

    def stops(entry, *args, **kwargs):
        if entry["server_id"] == "ACME-2":
            raise OSError("no space left")
        return write(entry, *args, **kwargs)

    monkeypatch.setattr(index_report, "write_index_report_html", stops)
    with pytest.raises(OSError):
        node.publish()
    monkeypatch.setattr(index_report, "write_index_report_html", write)
    assert node.publish()["published"] == 2


@pytest.mark.parametrize("held", ["", "{", '{"made_of": "x"}', "[]"])
def test_a_record_that_cannot_be_read_is_no_record(node, held):
    (node.out / index_report.MADE_OF_FILE).write_text(held, encoding="utf-8")
    assert node.publish()["published"] == 2


def test_the_record_is_no_data_file_of_a_page(node):
    """The showcase copies every ``.html`` and ``.json`` of the folder it is given."""
    from dbabrain.common import showcase

    assert (node.out / index_report.MADE_OF_FILE).is_file()
    assert not index_report.MADE_OF_FILE.endswith(showcase.SHOWCASE_EXTENSIONS)


def test_a_build_asked_for_by_hand_always_builds(node):
    assert node.publish(when_changed=False)["published"] == 2
    assert node.publish()["published"] == 0, "and the next pass finds what it wrote"


def test_the_scheduled_workflow_is_the_one_that_asks():
    assert "when_changed=True" in inspect.getsource(inventory_summary.build_inventory_workflow)
