"""Each block of the *Backups* and the *Restores* page, one by one: what it says in its head is what it lists.

As the server page's (``test_each_block_of_the_server_page_agrees_with_itself``): the rule of each block
(``backup_block_rules``) is run on the two pages of a node with backups, a log chain and a drill, on those of a node with none,
and on a page with one thing in that block made wrong, which has to be told.
"""

from __future__ import annotations

import re

import backup_block_rules as rules
import pytest
from published_case import published, read

from dbabrain.lib import report_blocks

BLOCKS = [(page, code) for page in ("backup", "restore") for code in report_blocks.codes(page)]
each_block = pytest.mark.parametrize(("page", "code"), BLOCKS)


@pytest.fixture
def folders(tmp_path_factory, monkeypatch):
    return published(tmp_path_factory, monkeypatch)


def test_every_block_of_the_two_pages_has_a_rule():
    assert set(rules.RULES) == set(BLOCKS), "a block is given its rule in backup_block_rules as it is added"


@each_block
def test_a_block_agrees_with_itself(folders, page, code):
    assert rules.faults(page, code, read(folders.open, f"{page}.html")) == []


@each_block
def test_a_block_of_a_node_with_no_backup_agrees_with_itself(folders, page, code):
    assert rules.faults(page, code, read(folders.fresh, f"{page}.html")) == []


REPOSITORY = ("<p class='br-repo'><b>ACME-REPO</b> - 2,510.3 GB used of 5,120.0 GB (<b>49.0%</b>), 1,000.0 GB free <span class='br-note'>"
              "3 server(s), 9 entries: A, B</span></p>")


def _first(pattern: str, put: str):
    """The first match in the page's block, written another way."""
    def spoil(text: str, code: str) -> str:
        part = rules.block(text, code)
        changed = re.sub(pattern, put, part, count=1, flags=re.S)
        assert changed != part, f"nothing in {code} to make wrong: {pattern}"
        return text.replace(part, changed, 1)
    return spoil


def _files_shown(text: str, _code: str) -> str:
    return re.sub(r'"shown":(\d+)', '"shown":77', text, count=1)


SPOILT = {
    ("backup", "title"): _first(r"snapshot [\d-]+ [\d:]+ \+\d\d", "snapshot today"),
    ("restore", "title"): _first(r"snapshot [\d-]+ [\d:]+ \+\d\d", "snapshot today"),
    ("backup", "repositories"): _first(r"</section>", REPOSITORY + "</section>"),
    ("restore", "repositories"): _first(r"</section>", REPOSITORY + "</section>"),
    ("backup", "backups"): _first(r">2 databases<", ">5 databases<"),
    ("backup", "files"): _files_shown,
    ("restore", "restore_points"): _first(r"<div class='rp-row'>", "<div class='rp-row'><div class='rp-name'>A third</div></div><div class='rp-row'>"),
    ("restore", "drills"): _first(r"<td>(\d+) / (\d+)</td>", "<td>9 / 1</td>"),
    ("restore", "restores"): _first(r"<div>&rarr;", "<div>to"),
}


@each_block
def test_a_thing_that_is_not_so_is_told(folders, page, code):
    text = read(folders.open, f"{page}.html")
    assert rules.faults(page, code, SPOILT[(page, code)](text, code)) != []
