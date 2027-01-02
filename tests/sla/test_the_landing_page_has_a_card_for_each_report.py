"""The landing page has a card for each published report, with what that report says of itself (2.7.0.54, X-1, X-2).

It had two cards, and the only status on it was the SLA's *FAILED* - red every day. A person who opened it saw one red word
and nothing of a backup. Each page now carries its own sentence on its stamp, and the card prints that, read from the page.
"""

from __future__ import annotations

import html
import re

from dbabrain.lib import page_banner
from dbabrain.sla import publish
from dbabrain.sla.publish import render_index_html


def _page(tmp_path, name: str, state: tuple[str, str] = ("", ""), moment: str = "2026-12-23 01:00:00 +07") -> None:
    (tmp_path / name).write_text(f"<html>{page_banner.render(title='x', snapshot_at=moment, state=state)}</html>", encoding="utf-8")


def _cards(page: str) -> dict[str, str]:
    return {href: " ".join(html.unescape(re.sub(r"<[^>]+>", " ", card)).split())
            for href, card in re.findall(r'<a class="hub-card[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)}


def test_each_published_report_has_its_card_and_its_own_state(tmp_path):
    _page(tmp_path, "database-inventory.html", ("CRITICAL", "23 of 77 servers critical, 8 of them with every alert silenced"))
    _page(tmp_path, "backup.html", ("CRITICAL", "13 policy violated, 3 aging, 5 compliant"))
    _page(tmp_path, "restore.html", ("WARNING", "19 of 47 databases proven; 18 out of date"))
    _page(tmp_path, "server-metrics.html")
    cards = _cards(render_index_html(directory=tmp_path))
    assert list(cards) == ["database-inventory.html", "server-metrics.html", "backup.html", "restore.html"], "the menu's order"
    assert "CRITICAL 13 policy violated, 3 aging, 5 compliant · 2026-12-23 01:00:00 +07" in cards["backup.html"]
    assert "WARNING 19 of 47 databases proven" in cards["restore.html"]
    assert "8 of them with every alert silenced" in cards["database-inventory.html"]
    assert "2026-12-23" not in cards["server-metrics.html"], "a page that says nothing of itself has no state on its card"


def test_a_report_that_was_never_published_says_so_and_what_publishes_it(tmp_path):
    """One rule for the six. Until 2.11 the inventory had such a card, four had none, and the SLA's linked to a page that
    was not there."""
    page = render_index_html(directory=tmp_path)
    assert _cards(page) == {}, "no link to a page that is not there"
    waiting = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", card)).split())
               for card in re.findall(r'<div class="hub-card disabled">(.*?</div>.*?)</div>', page, re.S)]
    assert len(waiting) == 6 and all("not published yet — made by" in card for card in waiting)
    assert "sla validate --publish-web" in waiting[2] and "reports inventory-workflow --beauty 1" in waiting[0]


def test_the_inventorys_newest_dated_page_answers_for_its_served_name(tmp_path):
    _page(tmp_path, "20261221_010000_database-inventory-report.html", ("CRITICAL", "70 of 77 servers critical"))
    _page(tmp_path, "20261223_010000_database-inventory-report.html", ("CRITICAL", "23 of 77 servers critical"))
    assert "23 of 77" in _cards(render_index_html(directory=tmp_path))["database-inventory.html"]


def test_the_sla_card_says_what_moved_beside_a_status_that_is_red_every_day(tmp_path):
    changed = "Since the previous run: 2 newly failing, 1 recovered, 0 worse, 0 better, 900 unchanged."
    fields = {"status": "FAILED", "passed_count": 617, "at_risk_count": 5, "burning_count": 0, "failed_count": 228, "no_data_count": 37}
    _page(tmp_path, "sla.html", publish._page_state(_Summary(**fields), changed))
    card = _cards(render_index_html(directory=tmp_path))["sla.html"]
    assert "CRITICAL FAILED · 617 passed / 5 at risk / 228 failed / 37 no-data · Since the previous run: 2 newly failing" in card


class _Summary:
    def __init__(self, **fields) -> None:
        self.__dict__.update(fields)


def test_what_a_page_says_of_itself_is_read_back_as_it_was_written():
    said = 'A & B: "5 of 7" <late>'
    page = page_banner.render(title="x", snapshot_at="2026-12-23 01:00:00 +07", state=("WARNING", said))
    assert page_banner.page_state(page) == ("WARNING", said, "2026-12-23 01:00:00 +07")
    assert page_banner.snapshot_stamp(page) == "2026-12-23 01:00:00 +07"
    assert page_banner.page_state("<p>no banner</p>") == ("", "", "")
