"""The pages of one folder wear one kit, one header, one banner, one menu and one footer - as they were published.

The frame was held on a page of three lines made for the test, and each report was believed to put it on in the same way.
A report is written by its own builder: it hands its moment over or forgets it, stands before another in the pass and is
offered by nobody, or is left as it was because nothing it shows is new. So the pages read here are those of a node's
folder, after its first pass, while a lockdown held, and after it was turned off (``published_case``).
"""

from __future__ import annotations

import html
import re

import pytest
from published_case import DETAIL, LANDING, LOCKED_WHY, PAGES, REPORTS, SQL, published, read

from dbabrain.db import lockdown_store, report_head
from dbabrain.lib import page_banner, page_frame, page_kit, report_pages
from dbabrain.lib.timezone import label_from_file_stamp
from dbabrain.reports import index_report

each_page = pytest.mark.parametrize("name", PAGES)
MENU = [LANDING, *REPORTS]
VERSION = (page_kit.SITE_KIT_DIR / "VERSION").read_text(encoding="utf-8").strip()


@pytest.fixture
def folders(tmp_path_factory, monkeypatch):
    return published(tmp_path_factory, monkeypatch)


def _markup(page: str) -> str:
    """The page's markup alone: no script, no stylesheet."""
    return re.sub(r"<(script|style)\b.*?</\1\s*>", "", page, flags=re.S)


def _part(page: str, opens: str, closes: str) -> str:
    [found] = re.findall(re.escape(opens) + r".*?" + re.escape(closes), _markup(page), re.S)
    return found


def _menu(page: str) -> list[str]:
    return re.findall(r'<a class="k-side__link[^"]*" href="([^"]+)"', _markup(page))


def _words(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _top(page: str) -> str:
    return _part(page, '<header class="k-topbar">', "</header>")


def _foot(page: str) -> str:
    return _part(page, '<footer class="dbo-foot">', "</footer>")


def _alerts(page: str) -> list[str]:
    return re.findall(r'<div class="dbo-alert" role="alert">(.*?)</div>', _markup(page), re.S)


def _heading(name: str) -> str:
    return report_pages.page("index-usage.html" if name == DETAIL else name).heading


# ------------------------------------------------------------------------------- the kit
@each_page
def test_a_page_carries_the_kits_three_sheets_once_and_its_own_rules_after_them(folders, name):
    page = read(folders.open, name)
    marks = [f"/* dbabrain.dev site kit {VERSION} - kit.css */", page_kit.MARKER, f"/* dbabrain.dev site kit {VERSION} - bs/kit-bs.css */"]
    sheets = [found.start() for found in re.finditer(r"<style\b", page)]

    assert [page.count(mark) for mark in marks] == [1, 1, 1]
    assert [page.index(mark) for mark in marks] == sorted(page.index(mark) for mark in marks)
    assert len(sheets) >= 2 and page.index(marks[-1]) < sheets[1], "the page's few rules apply over the kit's"


def test_every_page_of_a_folder_wears_the_same_version_of_the_kit(folders):
    """The sheet, the script and the menu's foot each say a version: a copy of the kit taken in part says two."""
    said = {name: set(re.findall(r"site kit (\d+\.\d+\.\d+)|KIT_VERSION = '(\d+\.\d+\.\d+)'|>kit (\d+\.\d+\.\d+)<", read(folders.open, name)))
            for name in PAGES}
    assert {name: {version for one in found for version in one if version} for name, found in said.items()} == dict.fromkeys(PAGES, {VERSION})


@each_page
def test_the_kits_script_is_in_the_head_once_and_the_theme_is_set_after_it(folders, name):
    page = read(folders.open, name)
    head = page[:page.index("</head>")]
    assert page.count(page_frame.SCRIPT_MARK) == head.count(page_frame.SCRIPT_MARK) == 1
    assert head.index(page_frame.SCRIPT_MARK) < head.index(page_frame.THEME_SYNC), "it reads the theme the script sets"
    assert head.index("charset") < 1024, "a browser looks for the page's letters in its first 1024 bytes"


@each_page
def test_a_page_names_nothing_a_browser_would_have_to_fetch(folders, name):
    page = read(folders.open, name)
    styles = "".join(re.findall(r"<style\b[^>]*>(.*?)</style>", page, re.S))
    assert not re.findall(r"<link\b|<script\b[^>]*\bsrc=|<(?:img|iframe|source)\b[^>]*\bsrc=[\"'](?!data:)", _markup(page) + "".join(
        re.findall(r"<script\b[^>]*>", page)))
    assert "@import" not in styles
    assert [url for url in re.findall(r"url\(\s*[\"']?([^\"')]{0,40})", styles) if not url.startswith(("data:", "#"))] == []


@each_page
def test_every_class_of_the_frame_that_the_kit_draws_has_its_rule_on_the_page(folders, name):
    """A page carries the rules of the words it holds: a rule left out leaves a menu with no place and a button with no shape."""
    page = read(folders.open, name)
    kit = (page_kit.SITE_KIT_DIR / "kit.css").read_text(encoding="utf-8")
    sheet = "".join(re.findall(r"<style\b[^>]*>(.*?)</style>", page, re.S))
    frame = _part(page, "<aside", "</aside>") + _top(page) + _foot(page) + '<div class="k-app"><div class="k-app__main"><main class="k-app__body">'
    used = {word for found in re.findall(r'class="([^"]+)"', frame) for word in found.split()} | set(page_frame.RUNTIME_WORDS.split())
    # The plain selectors of the frame's own words: one that asks for a word the page has not is not for it, and what a
    # selector with brackets does is seen in a browser alone.
    plain = re.sub(r"\([^()]*\)", "()", re.sub(r"/\*.*?\*/", "", kit, flags=re.S))
    selectors = {one.strip() for prelude in re.findall(r"([^{}]+)\{", plain) for one in prelude.split(",") if "(" not in one}
    due = {one for one in selectors if (words := set(re.findall(r"\.([A-Za-z][\w-]*)", one))) and words <= used}

    assert {".k-side", ".k-topbar", ".k-app__main", ".k-side.is-open", ".k-side-backdrop[hidden]"} <= due
    held = re.sub(r"\s+", "", sheet)
    assert sorted(one for one in due if re.sub(r"\s+", "", one) not in held) == []


@each_page
def test_every_icon_a_page_names_is_on_it_once(folders, name):
    markup = _markup(read(folders.open, name))
    named, held = set(re.findall(r'<use href="#([a-z0-9-]+)"', markup)), re.findall(r'<symbol id="([a-z0-9-]+)"', markup)
    assert named and sorted(held) == sorted(set(held)) and named <= set(held)


def test_every_page_of_the_list_has_an_icon_the_kit_carries():
    """The menu of a page added with a name the copy has no drawing of shows an empty square."""
    assert [page.file for page in report_pages.PAGES if not page_frame.symbol(page.icon)] == []


def test_a_page_whose_builder_gave_no_head_is_not_half_framed():
    page = page_kit.inline("<html><head><title>x</title></head><body><p>its text</p></body></html>")
    assert page_kit.MARKER in page and "<body><p>its text</p></body>" in page
    assert not page_frame.framed(page) and page_frame.SCRIPT_MARK not in page


# ------------------------------------------------------------------------------- the header
@each_page
def test_the_top_bar_names_the_page_and_whose_it_is(folders, name):
    title = re.search(r'<div class="k-topbar__title"><small>(.*?)</small><b>(.*?)</b></div>', _top(read(folders.open, name)))
    assert tuple(map(html.unescape, title.groups())) == (SQL if name == DETAIL else "DBA Brain", _heading(name) if name != DETAIL else "Index usage")


@each_page
def test_the_top_bar_holds_the_same_buttons_in_the_same_order(folders, name):
    top = _top(read(folders.open, name))
    assert re.findall(r'<button\b[^>]*\baria-label="([^"]+)"', top) == [
        "Menu", "Fold the menu", "Print or save as PDF", "Save the page as a picture", "Switch theme"]
    assert top.count("<button") == 5, "and none without its name"


@each_page
def test_the_top_bar_says_when_the_figures_are_of_with_the_clock_it_is_on(folders, name):
    stamp = page_banner.snapshot_stamp(read(folders.open, name))
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \+\d\d(:\d\d)?", stamp), stamp


def test_the_pages_of_one_pass_say_one_moment_in_the_top_bar_and_in_their_own_line(folders):
    pages = {name: read(folders.open, name) for name in ("database-inventory.html", "server-metrics.html", "backup.html", "restore.html")}
    stamp = next(path.name[:15] for path in folders.open.glob("*_database-inventory-report.html"))
    moment = label_from_file_stamp(stamp)

    assert {name: page_banner.snapshot_stamp(page) for name, page in pages.items()} == dict.fromkeys(pages, moment)
    titles = {name: _words(re.search(r'<div data-block="title">(.*?)</div>', page, re.S).group(1)) for name, page in pages.items()}
    assert all(moment in title for title in titles.values()), titles


def test_an_index_page_says_when_its_metric_was_read_and_not_when_it_was_written(folders):
    written = page_banner.snapshot_stamp(read(folders.open, "backup.html"))
    read_at = {page_banner.snapshot_stamp(read(folders.open, name)) for name in ("index-usage.html", DETAIL)}
    assert len(read_at) == 1 and max(read_at) < written, "the metric was read half an hour before the pass"


def test_each_page_has_a_name_of_its_own_in_the_browsers_tab(folders):
    titles = {name: re.search(r"<title>(.*?)</title>", read(folders.open, name), re.S).group(1).strip() for name in PAGES}
    assert all(titles.values()) and len(set(titles.values())) == len(PAGES), titles


# ------------------------------------------------------------------------------- the banner
@each_page
def test_while_a_lockdown_holds_it_is_the_first_thing_a_page_says(folders, name):
    page = read(folders.locked, name)
    main = _markup(page)[_markup(page).index('<main id="main"'):]
    assert main.startswith('<main id="main" class="k-app__body"><div class="dbo-alert" role="alert">LOCKDOWN ON since ')
    assert len(_alerts(page)) == 1


def test_every_page_says_the_lockdown_in_the_same_words_and_how_to_turn_it_off(folders):
    said = {alert for name in PAGES for alert in _alerts(read(folders.locked, name))}
    assert len(said) == 1 and "dbabrain control lockdown off" in said.pop()


@each_page
def test_the_reason_of_a_lockdown_is_printed_as_it_was_written(folders, name):
    [said] = _alerts(read(folders.locked, name))
    assert LOCKED_WHY in html.unescape(said) and "<from>" not in said


@each_page
def test_the_pass_after_a_lockdown_leaves_no_banner_and_no_room_for_one(folders, name):
    """The index pages too: they are left as they are when nothing they show is new, and the banner is something they show."""
    markup = _markup(read(folders.open, name))
    assert not _alerts(markup) and 'class="dbo-alert"' not in markup and "LOCKDOWN" not in markup
    assert not re.search(r'<main id="main" class="k-app__body">\s*<div[^>]*>\s*</div>', markup)


def test_a_store_that_cannot_be_read_for_a_lockdown_costs_no_page(monkeypatch, tmp_path):
    monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [tmp_path / "no folder" / "store.sqlite"])
    monkeypatch.setattr(lockdown_store, "_NOTICE", [])
    monkeypatch.setattr(lockdown_store.LockdownStore, "active", lambda _self: (_ for _ in ()).throw(ConnectionError("gone")))
    head = report_head.head("backup.html", snapshot_at="2026-12-31 08:00:00 +07")
    assert "dbo-alert" not in head and 'class="k-topbar"' in head and 'class="dbo-foot"' in head


# ------------------------------------------------------------------------------- the menu
@each_page
def test_from_any_page_the_menu_offers_the_overview_and_the_six_reports_in_one_order(folders, name):
    assert _menu(read(folders.open, name)) == MENU


@each_page
def test_the_page_a_reader_is_on_is_the_one_marked(folders, name):
    """A server's own index page is no entry: it is marked at the list it is reached from."""
    marked = re.findall(r'<a class="k-side__link is-active" href="([^"]+)" aria-current="page">', _markup(read(folders.open, name)))
    assert marked == ["index-usage.html" if name == DETAIL else name]


@pytest.mark.parametrize("which", ["first", "locked", "open", "fresh"])
def test_every_entry_of_every_menu_leads_to_a_page_that_is_there(folders, which):
    folder = getattr(folders, which)
    offered = {name: _menu(read(folder, name)) for name in PAGES if (folder / name).exists()}
    assert len(offered) >= 6 and all(offered.values())
    if which == "first":     # written one after another: a page may be offered once it is there, and those before it do not
        assert not [name for name in offered if name not in ("sla.html", LANDING) and "sla.html" in offered[name]]
    assert {file for files in offered.values() for file in files if not (folder / file).exists()} == {LANDING} - {
        LANDING if (folder / LANDING).exists() else ""}


def test_a_report_no_metric_was_read_for_is_offered_by_no_page(folders):
    pages = [path.name for path in folders.fresh.glob("*.html") if path.name in PAGES]
    assert sorted(pages) == sorted(set(PAGES) - {"index-usage.html", DETAIL})
    assert [name for name in pages if "index-usage.html" in _menu(read(folders.fresh, name))] == []


def test_the_landing_pages_cards_are_the_menus_reports_with_what_each_says_of_itself(folders):
    cards = {href: _words(card) for href, card in re.findall(
        r'<a class="hub-card[^"]*" href="([^"]+)">(.*?)</a>', _markup(read(folders.open, LANDING)), re.S)}
    assert list(cards) == list(REPORTS)
    for name in REPORTS:
        level, said, moment = page_banner.page_state(read(folders.open, name))
        assert _heading(name) in cards[name]
        assert not said or f"{level} {said} · {moment}".strip() in cards[name], name


# ------------------------------------------------------------------------------- the footer
@each_page
def test_a_page_ends_with_one_footer_that_names_it(folders, name):
    markup = _markup(read(folders.open, name))
    foot = _foot(markup)
    named = f"DBA Brain · {_heading(name)}" + (f" · {SQL}" if name == DETAIL else "")
    assert _words(foot).startswith(named + " From this node's own store")
    assert markup.count("<footer") == 1
    assert markup.rindex("data-block=") < markup.index(foot) and markup[markup.index(foot) + len(foot):].startswith("</main>")


@each_page
def test_the_footer_and_the_top_bar_say_one_moment(folders, name):
    page = read(folders.open, name)
    assert _words(_foot(page)).endswith(f"From this node's own store, as of {page_banner.snapshot_stamp(page)}")


def test_a_page_with_no_reading_claims_no_moment_in_its_footer(tmp_path):
    entry = {"server_id": SQL, "ip": "", "collected_at": "", "totals": {"indexes_total": 1}, "databases": [], "disabled": [],
             "droppable": [], "fragmented": []}
    page = index_report.write_index_list({SQL: entry}, tmp_path).read_text(encoding="utf-8")
    assert _words(_foot(page)) == "DBA Brain · Index usage From this node's own store"
    assert page_banner.snapshot_stamp(page) == ""
