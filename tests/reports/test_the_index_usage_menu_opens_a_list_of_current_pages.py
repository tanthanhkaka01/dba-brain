"""The menu's *Index usage* opens the list of the index reports, and a short sample prints no count to act on (2.7.0.52).

On 2026-12-22 the menu of every page opened the index report that came first by name. That server's index metric had
stopped, so what opened was a page of twelve days before, with nothing on it that said so. And one server's page led with
*7,159 droppable* from a day and a half of counters, above the line that said to drop nothing. How long a sample has to
be was stated twice, by the collector's SQL and by the page.

The metric's rows go into a store and the pages are written from it, as the reports app does.
"""

from __future__ import annotations

import datetime as dt
import html
import os
import re

import pytest
from conftest import metric_run

from dbabrain.db import DbaBrainStore
from dbabrain.lib import page_banner
from dbabrain.lib.sql_text import apply_sql_settings
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.reports import index_report
from dbabrain.reports.index_report import INDEX_PAGE, create_index_reports, html_file_name
from test_index_report import SQL_068

UTC = dt.timezone.utc
#: What the collector's SQL appends to a server's summary, in its own words.
SHORT = (" | SHORT SAMPLE: the usage DMVs reset on restart and this one covers only 1.5 day(s). Read the detail, but treat every "
         "unused/cold/droppable count as provisional until {days} days of uptime")


class Node:
    """A report root and the store its index pages are written from."""

    def __init__(self, tmp_path) -> None:
        self.path, self.out = tmp_path / "store.sqlite", tmp_path / "reports"
        DbaBrainStore(self.path).initialize()
        self.metrics, self.runs = MetricStore(self.path), 0

    def collect(self, server: str, *, uptime: str = "278.4", said: str = "", hours_ago: float = 1, never_read: int = 3) -> str:
        """One nightly collection of ``server``: its summary and ``never_read`` indexes nobody has read."""
        at = (dt.datetime.now(UTC) - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = [("index_usage :: summary", "summary", f"indexes_total=40, used=30, unused={never_read}, cold=0, disabled=0, "
                 f"droppable={never_read}, uptime_days={uptime}, counters_since=2026-12-20 13:12:21{said}")]
        rows += [(f"APP.dbo.T.IX_{n}", "user_updates",
                  "UNUSED: type_desc=NONCLUSTERED, is_unique=0, is_primary_key=0, is_unique_constraint=0, is_disabled=0, "
                  "user_seeks=0, user_scans=0, user_lookups=0, user_updates=9, last_read=never") for n in range(never_read)]
        self.runs += 1
        self.metrics.insert_results(run_id=metric_run(self.metrics, self.runs), results=[MetricResult(
            target_id=f"{server}/sqlserver/APP", server_id=server, ip="192.0.2.1", db_type="sqlserver", db_name="APP",
            metric_code="MAINTENANCE_INDEX_USAGE", metric_item=item, metric_value="0", metric_unit=unit, status="OK", importance=1,
            message=message, collected_at=at) for item, unit, message in rows])
        return at

    def publish(self, **options) -> dict:
        return create_index_reports(sqlite_path=self.path, output_dir=self.out, **options)

    def page(self, name: str) -> str:
        return (self.out / name).read_text(encoding="utf-8")


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


def _menu(page: str) -> dict[str, str]:
    return {re.sub(r"<[^>]+>", "", text): href for href, text in re.findall(r'<a class="k-side__link(?: is-active)?" href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)}


def _rows(table: str) -> list[list[str]]:
    return [[html.unescape(re.sub(r"<[^>]+>", "", cell)) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S) if "<td" in row]


def _tile(page: str, word: str) -> tuple[str, str]:
    [found] = [(number, label) for number, label in re.findall(r'<div class="num">([^<]*)</div><div class="lbl">([^<]*)</div>', page)
               if label.startswith(word)]
    return found


def test_the_menu_opens_the_list_and_the_list_every_server_with_when_it_was_read(node):
    node.collect("ACME-192-0-2-2")
    node.collect("ACME-192-0-2-1", hours_ago=30)
    node.publish()

    listed = node.page(INDEX_PAGE)
    for page in (listed, node.page(html_file_name("ACME-192-0-2-1"))):
        assert _menu(page)["Index usage"] == INDEX_PAGE
        assert re.search(rf'href="{INDEX_PAGE}" aria-current="page"', page), "marked as where the reader is"
        assert not re.search(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", re.sub(r'data-read-at="[^"]*"', "", page)), "one clock on a page"
    rows = _rows(listed)
    assert [row[0] for row in rows] == ["ACME-192-0-2-1", "ACME-192-0-2-2"]
    assert rows[0][3:] == ["278.4 days", "40", "3", "0", "0"]
    assert "Not collected any more" not in listed


def test_a_page_whose_metric_stopped_is_listed_apart_and_never_what_the_menu_opens(node):
    """The case that failed: first by name, twelve days old, and the menu's own answer."""
    node.collect("ACME-192-0-2-9")
    old = node.out / html_file_name("ACME-192-0-2-1")
    node.out.mkdir()
    old.write_text("a page of twelve days ago", encoding="utf-8")
    written = dt.datetime(2026, 12, 9, 18, 2, tzinfo=UTC).timestamp()
    os.utime(old, (written, written))
    node.publish()

    current, gone = node.page(INDEX_PAGE).split("Not collected any more")
    assert [row[0] for row in _rows(current)] == ["ACME-192-0-2-9"]
    [row] = _rows(gone)
    assert row[0] == "acme-192-0-2-1" and row[1].startswith("2026-12-")
    assert old.read_text(encoding="utf-8") == "a page of twelve days ago", "left as it was"


def test_each_page_says_how_long_ago_it_was_read_by_its_readers_clock(node):
    """Nobody writes the page of a server that is not collected again, so nothing written into it can say its age."""
    at = node.collect("S1")
    node.publish()
    for name in (INDEX_PAGE, html_file_name("S1")):
        assert f'data-read-at="{at}"' in node.page(name) and "' days')+' ago'" in node.page(name)


def test_a_short_sample_prints_no_count_of_what_to_drop(node):
    """192.0.2.131 on 2026-12-22: restarted a day and a half before, *7,159 droppable* on its first tile."""
    node.collect("S1", uptime="1.5", said=SHORT.format(days=7))
    node.publish()

    page, listed = node.page(html_file_name("S1")), node.page(INDEX_PAGE)
    for word in ("droppable", "unused", "cold"):
        assert _tile(page, word) == ("-", f"{word} - short sample: 1.5 of 7 days")
    assert _tile(page, "used") == ("30", "used"), "what was read is a fact on any sample"
    assert "Never read in 1.5 day(s) of counters, no drop candidates yet (3)" in page
    assert "then DROP" not in page and "wait — short sample" in page
    assert "since the instance restarted at 2026-12-20 13:12:21</div>" in page, "the moment, not the collector's sentence after it"
    assert "<b>Short sample — do not drop anything on the strength of this report.</b>" in page and "**" not in page
    assert _rows(listed)[0][5] == "short sample: 1.5 of 7 days"
    assert index_report._PEER_COLORS["ok"] in listed.split("<tbody>")[1]


def test_a_whole_sample_prints_the_count_and_the_action(node):
    node.collect("S1")
    node.publish()
    page = node.page(html_file_name("S1"))
    assert _tile(page, "droppable") == ("3", "droppable") and "Drop candidates (3)" in page and "review, then DROP" in page
    assert index_report._PEER_COLORS["warn"] in node.page(INDEX_PAGE).split("<tbody>")[1]


def test_how_long_a_sample_has_to_be_is_the_collectors_setting_and_the_page_repeats_it(node):
    """An ERP database with a month-end close asks 35 days: one setting, and the page holds no number beside it."""
    asked = apply_sql_settings(SQL_068.read_text(encoding="utf-8"), {"trusted_min_hours": 840})
    assert re.search(r"DECLARE @trusted_min_hours int = 840;", asked)
    for words in ("SHORT SAMPLE", "day(s). Read the detail", "until", "days of uptime", "sample too short"):
        assert words in asked, f"the page reads the collector's words {words!r}"
    node.collect("S1", uptime="20.0", said=SHORT.format(days=35))
    node.publish()
    page = node.page(html_file_name("S1"))
    assert _tile(page, "droppable")[1] == "droppable - short sample: 20.0 of 35 days"
    assert "20.0 day(s) of the 35 they need" in page


def test_a_reading_is_stored_once_however_often_its_page_is_rebuilt(node):
    """2.7.0.54, IX-3: 3,519 rows of 10 KB in three days, for a metric read once a night."""
    node.collect("S1", hours_ago=20)
    first, second = node.publish(), node.publish()
    assert (first["created"], first["unchanged"], first["published"]) == (1, 0, 1)
    assert (second["created"], second["unchanged"], second["published"]) == (0, 1, 1)
    node.collect("S1", hours_ago=1)
    assert node.publish()["created"] == 1, "the next night's reading is a report of its own"


def test_a_past_day_rebuilt_writes_that_days_copies_only(node):
    node.collect("S1")
    day = (dt.datetime.now(UTC) + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    node.publish(as_of=day, archive_only=True)
    names = sorted(path.name for path in node.out.iterdir())
    assert names == [f"{day[:10].replace('-', '')}_{name}" for name in (INDEX_PAGE, html_file_name("S1"))]


def test_a_root_with_no_index_report_offers_none(node):
    assert node.publish()["created"] == 0 and not node.out.exists()
    assert "Index usage" not in dict(page_banner.siblings_present(lambda name: name == "sla.html"))
