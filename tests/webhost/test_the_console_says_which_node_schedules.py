"""The console's first page says which node schedules.

With two nodes (2.7.0.20) each serves its own console, and the page of the node that stands by lists
every app command with yesterday's healthy runs - runs the *other* node started. Read without a word
about that, it says "this machine runs them", and the first person to stop the "idle" container stops
nothing, while the one to stop the busy one stops the schedule. So the overview opens with one
sentence: this node schedules, or which node does and that this one stands by.

Three things about that sentence are held here:

- it is the same sentence `db.cli scheduler-status` answers - one reading of the lease, not a second;
- a lease that cannot be read costs the sentence its content, never the page;
- a console given no way to read the lease (a test's, an older caller's) shows nothing rather than a
  guess.
"""

from __future__ import annotations

from dbabrain.webhost import pages
from dbabrain.webhost.app import WebApp


def _overview(scheduler) -> str:
    return pages.overview_page(prefix="/dbabrain", session={"username": "ops", "level": 100}, blocks=[],
                               can_edit=True, can_run=True, generated_at="2026-12-22 10:00",
                               scheduler=scheduler)


def _note(read):
    """`WebApp.scheduler_note` with nothing of the app but the reader it was given."""
    app = WebApp.__new__(WebApp)
    app.scheduler = read
    return app.scheduler_note()


HOLDER = {"this_node": "node-a", "this_node_holds": True, "settings": {"lease_seconds": 60},
          "lease": {"held": True, "number": 4, "holder_node": "node-a", "holder_host": "dbabrain",
                    "holder_version": "2.7.0", "seconds_left": 52.0},
          "nodes": [{"node": "node-b", "live": True, "holds_lease": False}], "handover": None}
STANDBY = {**HOLDER, "this_node": "node-b", "this_node_holds": False}


def test_the_holders_page_says_this_node_schedules():
    note = _note(lambda: HOLDER)
    page = _overview(note)

    assert note["schedules_here"] is True
    assert '<div class="alert ok"' in page
    assert "<b>Scheduler.</b> this node schedules: lease 4, 52 s left of it" in page
    assert "1 node(s) standing by" in page


def test_a_standbys_page_names_the_node_that_schedules_and_whose_commands_these_are():
    note = _note(lambda: STANDBY)
    page = _overview(note)

    assert note["schedules_here"] is False
    assert '<div class="alert warn"' in page
    assert "node node-a on dbabrain schedules" in page and "this node (node-b) stands by" in page
    assert "The commands on this page are started by the node that holds the scheduler lease" in page
    assert "a run asked for here is answered by that node" in page


def test_the_sentence_comes_before_the_commands():
    page = _overview(_note(lambda: STANDBY))

    assert page.index("<b>Scheduler.</b>") < page.index("<h2>Overview</h2>")


def test_a_lease_that_cannot_be_read_costs_the_sentence_never_the_page():
    def unreadable():
        raise ConnectionError("the store did not answer")

    note = _note(unreadable)
    page = _overview(note)

    assert note == {"text": "the scheduler lease could not be read: ConnectionError: the store did not answer",
                    "schedules_here": False}
    assert "the scheduler lease could not be read" in page and "<h2>Overview</h2>" in page


def test_a_console_given_no_way_to_read_the_lease_shows_no_sentence():
    assert _note(None) is None
    assert "<b>Scheduler.</b>" not in _overview(None)


def test_what_the_store_answered_is_escaped_into_the_page():
    """A host name is whatever the container was called: it is text, not markup."""
    rep = {**STANDBY, "lease": {**STANDBY["lease"], "holder_host": "<b>x</b>"}}

    page = _overview(_note(lambda: rep))

    assert "&lt;b&gt;x&lt;/b&gt;" in page and "on <b>x</b> schedules" not in page
