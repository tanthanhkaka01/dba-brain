"""The menu, the header, the banner and the footer of each published page, used in a browser as a reader uses them.

The markup of the frame is one and the same on every page; what a reader gets is not only the markup. The kit's script runs
beside the page's own, its sheet is cut down to the words each page holds, and each page has rules of its own over it. Each of
the three has failed by itself while the markup was right: the mark of the page one is on was taken off by the script, a
picture's text ran under the menu, a table pushed the page past the edge of a phone. So each page is opened, once wide and
once as narrow as a phone, and every part of the frame is pressed.
"""

from __future__ import annotations

import pytest
from browser_case import DESKTOP, PHONE, Answers, Look, needs_browser
from published_case import DETAIL, LANDING, PAGES, REPORTS, published

from dbabrain.lib import page_kit, report_pages

pytestmark = [needs_browser, pytest.mark.slow]
each_page = pytest.mark.parametrize("name", PAGES)
MENU = [LANDING, *REPORTS]

#: A page as it opens on a desktop, then each thing its frame can do, put back after it is pressed.
WIDE_ASK = """
const side = one(".k-side"), top = one(".k-topbar"), main = one(".k-app__main"), foot = one(".dbo-foot");
const links = all(".k-side__link"), marked = links.filter(a => a.classList.contains("is-active"));
const look = () => ({side: box(side), top: box(top), main: box(main)});
const readable = () => Object.fromEntries([["title", "h1"], ["menu entry", ".k-side__link:not(.is-active)"], ["marked entry", ".k-side__link.is-active"],
  ["header", ".k-topbar__title b"], ["scope", ".k-topbar__title small"], ["moment", ".dbo-stamp"], ["footer", ".dbo-foot"]].map(([what, css]) => [what, one(css) ? contrast(one(css)) : 0]));
const said = {opened: look(), theme: root.getAttribute("data-theme"), tabler: root.getAttribute("data-bs-theme")};
said.look = {paper: paper(document.body), font: getComputedStyle(document.body).fontFamily, size: getComputedStyle(document.body).fontSize,
  header: [paper(top), box(top).height], menu: [paper(side), box(side).width], entry: [getComputedStyle(links[0]).fontSize, box(links[0]).height],
  title: [getComputedStyle(one("h1")).fontFamily, getComputedStyle(one("h1")).fontSize]};
said.kit = words(one("[data-k-kit-version]"));
said.marked = marked.map(words);
said.stands_out = marked.length === 1 && String(paper(marked[0])) !== String(paper(links.find(a => a !== marked[0])));
said.leads = await Promise.all(links.map(async a => [a.getAttribute("href"), (await fetch(a.href)).status, new URL(a.href).host === location.host]));
said.icons = all(".k-app use").map(use => [use.getAttribute("href"), !!one("symbol" + use.getAttribute("href"))]).filter(([, held]) => !held);
said.light = readable();
one("[data-theme-toggle]").click();
await still();
said.dark = readable();
said.after_dark = {theme: root.getAttribute("data-theme"), tabler: root.getAttribute("data-bs-theme"), kept: localStorage.getItem("theme"),
  paper: paper(document.body), label: one("[data-theme-toggle]").getAttribute("aria-label")};
one("[data-k-print]").click();
dispatchEvent(new Event("beforeprint"));
await still();
said.on_paper = [root.getAttribute("data-theme"), root.getAttribute("data-bs-theme")];
dispatchEvent(new Event("afterprint"));
said.after_paper = root.getAttribute("data-theme");
said.printed = printed.length;
one("[data-theme-toggle]").click();
one("[data-k-side-fold]").click();
await still();
said.folded = {...look(), names: all(".k-side__text, .k-side__label, .k-brand__name, .k-side__foot span").filter(seen).map(words),
  icons: all(".k-side__link svg").filter(seen).length, pressed: one("[data-k-side-fold]").getAttribute("aria-pressed"), kept: localStorage.getItem("k-side")};
one("[data-k-side-fold]").click();
await still();
said.unfolded = {...look(), kept: localStorage.getItem("k-side")};
scrollTo({top: root.scrollHeight, behavior: "instant"});
await still();
said.at_the_end = {...look(), foot: box(foot), height: innerHeight, scrolled: scrollY, under: document.elementFromPoint(box(foot).left + 5, box(foot).top + box(foot).height / 2)?.closest(".dbo-foot") !== null};
said.last_block = Math.max(...all("[data-block]").map(el => box(el).bottom));
return said;"""

NARROW_ASK = """
const side = one(".k-side"), opener = one("[data-k-side-open]"), behind = one(".k-side-backdrop");
const drawer = () => ({left: box(side).left, right: box(side).right, behind: seen(behind), told: opener.getAttribute("aria-expanded")});
const press = async act => { act(); await still(); return drawer(); };
return {opened: drawer(), width: root.clientWidth, wide: root.scrollWidth,
  buttons: all(".k-topbar button").filter(seen).map(b => [b.getAttribute("aria-label"), box(b).left, box(b).right]),
  title: box(one(".k-topbar__title")), stamp: box(one(".dbo-stamp")), foot: all(".dbo-foot span").map(box),
  pressed: await press(() => opener.click()), entries: all(".k-side__link").filter(seen).map(words),
  escaped: await press(() => document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape"}))),
  again: await press(() => opener.click()), beside: await press(() => behind.click())};"""

KEPT_ASK = """return {theme: root.getAttribute("data-theme"), tabler: root.getAttribute("data-bs-theme"), menu: box(one(".k-side")).width};"""

BANNER_ASK = """const said = one(".dbo-alert"), title = one("h1");
return {box: box(said), seen: seen(said), top: box(one(".k-topbar")).bottom, title: box(title).top, height: innerHeight, width: root.clientWidth,
  contrast: contrast(said), paper: paper(said), around: paper(said.parentElement), words: words(said)};"""

#: Storage a browser refuses: a private window, a policy.
NO_STORAGE = '<script>Object.defineProperty(window, "localStorage", {get() { throw new Error("refused"); }});</script>'
#: A page's own script that stops at the first thing it looks for.
STOPS = '<script>document.getElementById = () => { throw new Error("the page\'s script stopped"); };</script>'
#: The pages that a script of their own draws, whole or in part.
DRAWN = ("database-inventory.html", "server-metrics.html", "sla.html", "backup.html")

USE_ASK = """one("[data-theme-toggle]").click();
const dark = root.getAttribute("data-theme");
one("[data-k-side-fold]").click();
return {dark, folded: root.getAttribute("data-k-side"), menu: all(".k-side__link").filter(seen).length, foot: seen(one(".dbo-foot"))};"""

#: *Save as picture*, pressed: the file it hands over, read back as the picture it is.
PICTURE_ASK = """const button = one("[data-k-capture]");
%s
button.click();
await until(() => saved.length || alerts.length, 20000); await until(() => !button.disabled);
const said = {names: saved.map(file => file.name), alerts, pressed: button.disabled, tall: root.scrollHeight, width: root.clientWidth};
if (saved.length){
  const blob = await (await fetch(saved[0].href)).blob(), picture = await createImageBitmap(blob), canvas = document.createElement("canvas");
  canvas.width = 200; canvas.height = 200;
  const ink = canvas.getContext("2d"); ink.drawImage(picture, 0, 0, 1366, 900, 0, 0, 200, 200);
  const dots = ink.getImageData(0, 0, 200, 200).data, colours = new Set();
  for (let at = 0; at < dots.length; at += 4) colours.add(dots[at] + "," + dots[at + 1] + "," + dots[at + 2]);
  Object.assign(said, {type: blob.type, size: [picture.width, picture.height], colours: colours.size});
}
const now = new Date(), two = n => String(n).padStart(2, "0");
return {...said, day: `${now.getFullYear()}${two(now.getMonth() + 1)}${two(now.getDate())}`};"""
LONGER = """const more = document.createElement("div"); more.style.height = "33000px"; one("main").append(more);"""
NO_PICTURE = '<script>HTMLImageElement.prototype.decode = () => Promise.reject(new Error("not drawn"));</script>'

LOOKS = [
    *(Look(f"wide {name}", name, WIDE_ASK) for name in PAGES),
    *(Look(f"narrow {name}", name, NARROW_ASK, PHONE) for name in PAGES),
    *(Look(f"kept {name}", name, KEPT_ASK, kept=(("theme", "dark"), ("k-side", "folded"))) for name in PAGES),
    *(Look(f"narrow folded {name}", name, NARROW_ASK, PHONE, kept=(("k-side", "folded"),)) for name in PAGES),
    *(Look(f"banner {where} {name}", name, BANNER_ASK, size, of="locked") for name in PAGES for where, size in (("wide", DESKTOP), ("narrow", PHONE))),
    Look("no storage", "backup.html", USE_ASK, before=NO_STORAGE),
    *(Look(f"stopped {name}", name, USE_ASK, before=STOPS) for name in DRAWN),
    Look("picture", "restore.html", PICTURE_ASK % ""),
    Look("picture of a long page", "restore.html", PICTURE_ASK % LONGER),
    Look("no picture", "restore.html", PICTURE_ASK % "", before=NO_PICTURE),
    Look("a past day", "sla.html?date=20261201", 'return all(".k-side__link, .k-brand").map(a => a.getAttribute("href"));'),
]
ANSWERS = Answers(LOOKS)


@pytest.fixture
def said(tmp_path_factory, monkeypatch):
    return ANSWERS.ask(published(tmp_path_factory, monkeypatch).root, tmp_path_factory.mktemp("browser"))


# ------------------------------------------------------------------------------- the kit
def test_the_pages_look_as_one_paper_face_header_menu_and_title(said):
    """What a reader sees of the kit, as the browser worked it out: a page's own rule over it shows here alone."""
    looks = {name: said(f"wide {name}")["look"] for name in PAGES}
    first = looks[PAGES[0]]
    assert {name: {part: value for part, value in look.items() if value != first[part]} for name, look in looks.items()} == dict.fromkeys(PAGES, {})


@each_page
def test_the_script_and_the_sheet_a_page_carries_are_of_one_version(said, name):
    assert said(f"wide {name}")["kit"] == f"kit {page_kit.site_kit_version()}", "the script writes its own over the page's"


@each_page
def test_the_theme_button_turns_the_whole_page_dark_and_is_remembered(said, name):
    look = said(f"wide {name}")
    assert (look["theme"], look["tabler"]) == ("light", "light")
    after = look["after_dark"]
    assert (after["theme"], after["tabler"], after["kept"]) == ("dark", "dark", "dark")
    assert sum(after["paper"][:3]) < 200 < sum(look["look"]["paper"][:3]) and after["label"] == "Switch to light mode"


@each_page
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_word_of_the_frame_can_be_read_in_both_themes(said, name, theme):
    """WCAG's 4.5 to 1 for text of this size, between a word and what is behind it."""
    faint = {what: round(ratio, 2) for what, ratio in said(f"wide {name}")[theme].items() if ratio < 4.5}
    assert not faint


@each_page
def test_a_page_opens_as_the_reader_left_the_one_before(said, name):
    look = said(f"kept {name}")
    assert (look["theme"], look["tabler"]) == ("dark", "dark")
    assert look["menu"] < 100 < said(f"wide {name}")["opened"]["side"]["width"]


@each_page
def test_every_icon_of_the_frame_is_drawn(said, name):
    assert said(f"wide {name}")["icons"] == []


def test_a_browser_that_keeps_nothing_still_changes_the_theme_and_folds_the_menu(said):
    assert said("no storage") == {"dark": "dark", "folded": "folded", "menu": len(MENU), "foot": True}


# ------------------------------------------------------------------------------- the header
@each_page
def test_the_header_stands_beside_the_menu_and_over_nothing(said, name):
    opened = said(f"wide {name}")["opened"]
    assert opened["top"]["top"] == 0 and opened["top"]["left"] == opened["side"]["right"] == opened["main"]["left"]
    assert opened["top"]["right"] == DESKTOP[0]


@each_page
def test_the_header_and_the_menu_stay_in_sight_at_the_end_of_a_page(said, name):
    end = said(f"wide {name}")["at_the_end"]
    assert end["scrolled"] > 0 or name == "index-usage.html", "the one page here that fits a window"
    assert abs(end["top"]["top"]) < 1 and abs(end["side"]["top"]) < 1 and end["side"]["bottom"] > end["height"] - 1


@each_page
def test_the_print_button_prints_once_and_on_paper_a_dark_page_is_light(said, name):
    look = said(f"wide {name}")
    assert look["printed"] == 1
    assert look["on_paper"] == ["light", "light"] and look["after_paper"] == "dark", "and it is dark again after"


def test_the_picture_button_saves_the_page_as_it_is_on_the_screen(said):
    look = said("picture")
    [name] = look["names"]
    assert name.startswith(f"Restores_{look['day']}_") and name.endswith(".png") and not look["alerts"] and not look["pressed"]
    assert look["type"] == "image/png" and look["size"] == [look["width"], look["tall"]]
    assert look["colours"] > 50, "the page, and not a sheet of one colour"


def test_the_picture_of_a_page_longer_than_a_browser_draws_is_its_top_and_says_how_much(said):
    look = said("picture of a long page")
    [name] = look["names"]
    assert look["tall"] > 32000 and look["size"][1] == 32000
    assert name.endswith(f"_top-32000-of-{look['tall']}px.png")


def test_a_browser_that_cannot_draw_the_page_says_so_and_saves_nothing(said):
    look = said("no picture")
    assert look["names"] == [] and not look["pressed"]
    [says] = look["alerts"]
    assert "could not draw the page as a picture (not drawn)" in says and "Print / Save as PDF keeps the whole page." in says


@each_page
def test_on_a_phone_every_button_of_the_header_is_in_reach_and_covers_no_word(said, name):
    look = said(f"narrow {name}")
    buttons = sorted(look["buttons"], key=lambda button: button[1])
    assert [label for label, *_ in buttons] == ["Menu", "Print or save as PDF", "Save the page as a picture", "Switch to dark mode"]
    assert all(0 <= left and right <= PHONE[0] for _label, left, right in buttons)
    assert buttons[0][2] <= look["title"]["left"] and look["title"]["right"] <= look["stamp"]["left"] + 1
    assert look["stamp"]["right"] <= buttons[1][1] + 1


@pytest.mark.parametrize("name", DRAWN)
def test_the_frame_works_on_a_page_whose_own_script_stopped(said, name):
    assert any("the page's script stopped" in one for one in said.wrong(f"stopped {name}")), "it did stop"
    assert said(f"stopped {name}") == {"dark": "dark", "folded": "folded", "menu": len(MENU), "foot": True}


# ------------------------------------------------------------------------------- the banner
@each_page
@pytest.mark.parametrize("where", ["wide", "narrow"])
def test_a_lockdown_is_seen_without_scrolling_above_the_title(said, name, where):
    look = said(f"banner {where} {name}")
    at = look["box"]
    assert look["seen"] and look["top"] <= at["top"] < at["bottom"] <= look["title"]
    assert at["bottom"] <= look["height"] and 0 <= at["left"] and at["right"] <= look["width"]


@each_page
def test_a_lockdown_is_red_and_can_be_read(said, name):
    """Tabler's danger alert, its own red on its own light red: 4.2 to 1, over the 3 to 1 that WCAG asks of the largest text only."""
    look = said(f"banner wide {name}")
    red, green, blue, _solid = look["paper"]
    assert look["paper"] != look["around"] and red > green and red > blue
    assert look["contrast"] > 4


# ------------------------------------------------------------------------------- the menu
@each_page
def test_the_page_one_is_on_is_marked_after_the_kits_script_has_run(said, name):
    label = report_pages.page("index-usage.html" if name == DETAIL else name).label
    look = said(f"wide {name}")
    assert look["marked"] == [label] and look["stands_out"], "and it is seen to be"


@each_page
def test_each_entry_of_the_menu_answers_from_any_page(said, name):
    assert said(f"wide {name}")["leads"] == [[file, 200, True] for file in MENU]


@each_page
def test_the_menu_folds_to_its_icons_and_gives_the_page_its_room(said, name):
    look = said(f"wide {name}")
    folded, opened = look["folded"], look["opened"]
    assert folded["side"]["width"] < 100 < opened["side"]["width"]
    assert folded["main"]["left"] == folded["side"]["right"] and folded["main"]["width"] > opened["main"]["width"]
    assert folded["icons"] == len(MENU) and (folded["pressed"], folded["kept"]) == ("true", "folded")


@each_page
def test_a_folded_menu_shows_no_part_of_a_name(said, name):
    """A menu of 64 px showed the D of *DBA Brain* beside the mark, and *dbabr*, *kit 1* at its foot."""
    assert said(f"wide {name}")["folded"]["names"] == []


@each_page
def test_the_menu_unfolds_to_what_it_was(said, name):
    look = said(f"wide {name}")
    assert look["unfolded"] == {**look["opened"], "kept": None}


@each_page
def test_on_a_phone_the_menu_is_away_until_it_is_asked_for(said, name):
    look = said(f"narrow {name}")
    assert look["opened"]["right"] <= 0 and not look["opened"]["behind"]
    pressed = look["pressed"]
    assert pressed["left"] == 0 and pressed["right"] < PHONE[0] and pressed["behind"] and pressed["told"] == "true"
    assert look["entries"] == [report_pages.page(file).label for file in MENU]


@each_page
def test_on_a_phone_escape_and_a_press_beside_it_put_the_menu_away(said, name):
    look = said(f"narrow {name}")
    assert look["again"] == look["pressed"]
    for closed in (look["escaped"], look["beside"]):
        assert closed["right"] <= 0 and not closed["behind"] and closed["told"] == "false"


@each_page
def test_a_menu_folded_on_a_wide_window_is_whole_in_a_narrow_one(said, name):
    """The kit marks a folded page on ``<html>`` with the menu's own word, took that for the menu, and its script broke off: the window made
    narrow, the button of the menu opened nothing (2.11.0.91)."""
    assert said.wrong(f"narrow folded {name}") == []
    folded, never = said(f"narrow folded {name}"), said(f"narrow {name}")
    assert {part: folded[part] for part in ("opened", "pressed", "entries", "escaped", "beside")} == {
        part: never[part] for part in ("opened", "pressed", "entries", "escaped", "beside")}


def test_the_menu_of_a_past_days_page_leads_to_that_day_after_every_script_has_run(said):
    assert said("a past day") == ["index.html?date=20261201", *(f"{file}?date=20261201" for file in MENU)]


# ------------------------------------------------------------------------------- the footer
@each_page
def test_the_footer_stands_under_all_that_a_page_drew(said, name):
    """The server and the fleet page draw themselves after they are loaded: a footer placed before that would be in the middle."""
    look = said(f"wide {name}")
    end = look["at_the_end"]
    assert look["last_block"] <= end["foot"]["top"] and end["foot"]["bottom"] <= end["height"]
    assert end["foot"]["left"] >= end["main"]["left"] and end["foot"]["right"] <= DESKTOP[0] and end["under"]


@each_page
def test_on_a_phone_both_halves_of_the_footer_are_whole(said, name):
    left, right = said(f"narrow {name}")["foot"]
    assert all(0 <= half["left"] and half["right"] <= PHONE[0] and half["height"] > 0 for half in (left, right))
    assert left["bottom"] <= right["top"] or left["right"] <= right["left"], "one under the other, or beside it"
