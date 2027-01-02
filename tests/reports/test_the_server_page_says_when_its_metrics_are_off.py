"""A server whose metrics are switched off says so on its page, with since when and why.

G-14 (2.1): server-metrics.html for 100.197 showed only inventory fields and the operator asked why
so little - metrics.enabled was false there, and nothing on the page said it. A reader of an empty
page cannot tell "nothing is wrong" from "nothing is looked at"; the note tells them which.
"""

from pathlib import Path

from dbabrain.lib import report_blocks
from dbabrain.reports.server_report import build_payload, collection_state

TEMPLATE = Path(__file__).resolve().parents[2] / "dbabrain" / "reports" / "templates" / "server_report.html"


def test_a_collecting_server_carries_no_note():
    assert collection_state({"server_id": "S1", "metrics": {"enabled": True}}) == {}
    assert collection_state({"server_id": "S1"}) == {}
    assert collection_state(None) == {}


def test_metrics_switched_off_say_since_when_and_why_from_the_toggles_note():
    record = {"server_id": "S1", "metrics": {"enabled": False, "off_notes": {
        "all": {"at": "2026-12-01T03:00:00Z", "reason": "rights missing"}}}}
    assert collection_state(record) == {"off": True, "scope": "all", "since": "2026-12-01T03:00:00Z",
                                        "reason": "rights missing"}


def test_a_switch_made_by_hand_before_the_note_existed_is_still_said():
    state = collection_state({"server_id": "S1", "metrics": {"enabled": False}})
    assert state == {"off": True, "scope": "all", "since": "", "reason": ""}


def test_a_server_switched_off_altogether_says_that_rather_than_metrics():
    assert collection_state({"server_id": "S1", "active": False})["scope"] == "server"


def test_a_collector_class_switched_off_is_named_with_its_note():
    record = {"server_id": "S1", "metrics": {"disabled_collector_types": ["cmd"], "off_notes": {
        "collector:cmd": {"at": "2026-12-02T00:00:00Z"}}}}
    assert collection_state(record) == {"off": False, "collectorsOff": [
        {"collector": "cmd", "since": "2026-12-02T00:00:00Z", "reason": ""}]}


def test_the_payload_carries_it_and_the_page_draws_it_first():
    assert build_payload([], [], now=0, collection={"off": True, "scope": "all"})["collection"]["off"] is True
    assert build_payload([], [], now=0)["collection"] == {}
    page = TEMPLATE.read_text(encoding="utf-8")
    drawn = report_blocks.codes("server_metrics", without=report_blocks.IN_THE_SERVER_PAGE)
    assert drawn[:2] == ("collection", "verdict") and "collection: () => collectionNote(d.collection)" in page
    assert "Metrics are switched off for this server" in page
