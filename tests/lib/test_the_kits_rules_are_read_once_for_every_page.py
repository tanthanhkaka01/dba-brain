"""The kit's stylesheets are worked out once a process, and each page still carries the rules of its own words alone.

A build writes thirty pages from the same two sheets, and read them - 800 KB, every selector, every alias - again for each: a
tenth of the build's CPU. What differs from page to page is the words on it.
"""

from __future__ import annotations

from dbabrain.lib import page_kit


def test_a_second_page_reads_no_sheet_again(monkeypatch):
    page_kit.stylesheet('<p class="card">')
    read = []
    monkeypatch.setattr(page_kit, "_split_blocks", lambda css: read.append(css) or [])
    assert ".btn" in page_kit.stylesheet('<a class="btn">')
    assert read == []


def test_a_page_carries_the_rules_of_its_own_words_whatever_page_came_before():
    alone = page_kit.stylesheet('<p class="card">')
    page_kit.stylesheet('<table class="table table-sm"><td class="badge b-crit kpi">')
    after = page_kit.stylesheet('<p class="card">')
    # Answered here: a failure that explains itself over half a megabyte of stylesheet takes minutes to print.
    same, its_own, the_others = after == alone, ".card{" in after.replace(",", "{"), ".table>" in after
    assert (same, its_own, the_others) == (True, True, False)


def test_a_page_with_names_of_its_own_gets_them_and_the_next_page_does_not():
    named = page_kit.stylesheet('<p class="mine">', {"card": (".mine",)})
    assert ".mine" in named and ".mine" not in page_kit.stylesheet('<p class="mine">')


def test_a_rule_for_any_of_several_names_is_carried_by_a_page_that_has_one_of_them():
    """The kit hides what a folded menu has no room for by one rule that names five classes; no report has all five."""
    rule = "k-side__foot span)"
    assert rule in page_kit.stylesheet('<html data-k-side="folded"><nav class="k-side"><b class="k-brand__name">')
    assert rule not in page_kit.stylesheet('<html data-k-side="folded"><nav class="k-side">')
