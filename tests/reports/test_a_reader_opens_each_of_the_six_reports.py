"""Each of the six reports, opened in a browser and used: what it draws, and what answers when it is pressed.

The tests of a report hold its figures, read out of its markup or out of one function of its script. Between them and the
reader stood the page as a whole: on 2026-11-11 two parts of the server page each declared one name, and it said *Loading...*
of every server while all its tests passed. So the pages of a node's folder (``published_case``) are opened as they were
published, their scripts run to the end, and each is asked what its reader asks of it: which servers, this one server, this
one system, these files, that day.
"""

from __future__ import annotations

import re

import pytest
from browser_case import PHONE, Answers, Look, needs_browser
from published_case import CODES, DETAIL, ENGINES, HOST, HOSTILE, PAGES, PG, SQL, published, read, series_of

from dbabrain.lib import report_blocks, report_pages
from dbabrain.reports import index_report, server_report

pytestmark = pytest.mark.slow
each_page = pytest.mark.parametrize("name", PAGES)
FRESH = [name for name in PAGES if not name.startswith("index-usage")]
WIDTHS = (PHONE[0], 768, 1366, 1920)
FLEET, SERVER, SLA, BACKUP, RESTORE, INDEX = (report_pages.page(file).file for file in (
    "database-inventory.html", "server-metrics.html", "sla.html", "backup.html", "restore.html", "index-usage.html"))

#: What every page is asked: its blocks, all its words, what it fetched, and how wide it is in each window.
WHOLE_ASK = """await still();
const said = {blocks: all("[data-block]").map(b => b.dataset.block), empty: all("[data-block]").filter(b => !words(b) && !b.querySelector("svg")).map(b => b.dataset.block),
  words: (() => { const copy = one("main").cloneNode(true); copy.querySelectorAll("script, style").forEach(e => e.remove()); return copy.textContent.replace(/\\s+/g, " "); })(),
  asked, elsewhere: performance.getEntriesByType("resource").map(e => e.name).filter(url => new URL(url).host !== location.host),
  ran: window.__ran || 0, widths: {}};
for (const width of %s){ frameElement.style.width = width + "px"; await still(); said.widths[width] = root.scrollWidth - root.clientWidth; }
return said;""" % list(WIDTHS)

FLEET_ASK = """return {rows: all("#matrix tbody tr").map(tr => ({server: words(tr.querySelector(".role")), leads: tr.querySelector("a.srv-link")?.getAttribute("href"),
    status: words(tr.lastElementChild)})),
  tiles: Object.fromEntries(all("#kpiStrip .kpi").map(k => [words(k.querySelector(".lbl")).toLowerCase(), words(k.querySelector(".num"))])),
  cards: all("#triage .tcard").map(card => ["crit", "warn", "info"].findIndex(level => card.classList.contains(level))),
  over: [seen(one("#overSection")), all("#over tbody tr").length, words(one("#overSection h2"))], refused: seen(one("#refusedSection")),
  restarts: words(one('[data-block="restarts"]'))};"""

SERVER_NOW = """({title: words(one("#hostTitle")), address: location.search, on: all("#picker button.on").map(words), restart: words(one("#restartBlock")),
  charts: all('[data-block="indicators"] svg').length, blocks: all("#body [data-block]").length, databases: words(one('[data-block="databases"]')), body: words(one("#body")).slice(0, 300)})"""
SERVER_ASK = f"""const pages = {{opened: {SERVER_NOW}}};
const sections = all("#picker .plabel").map(words);
for (const name of all("#picker button").map(words)){{
  all("#picker button").find(b => words(b) === name).click();
  await until(() => words(one("#hostTitle")) === name); await drawn(); await still();
  pages[name] = {SERVER_NOW};
}}
all("#body details").forEach(part => {{ part.open = true; }});
await still();
return {{pages, sections, folds: all("#body details").length, asked, frame: [all(".k-side__link").length, seen(one(".dbo-foot"))]}};"""
ONE_SERVER_ASK = f"await still(); return {{...{SERVER_NOW}, frame: [all('.k-side__link').length, seen(one('.dbo-foot'))]}};"

#: The made-up servers have short names. A real one is an address, an engine and a port: 31 characters, and nothing limits it to that.
LONG_NAME_ASK = """const name = all("#picker button").at(-1).lastChild, said = {};
for (const long of ["ACME-192-0-2-108-MSSQL2025-1435", "ACME-192-0-2-108-" + "A".repeat(60)]){ name.textContent = long; await still(); said[long.length] = root.scrollWidth - root.clientWidth; }
return said;"""

#: What is short in made-up data and long on a node: an event of the host's log with a path in it, a server and how many
#: files it has, an objective, what a finding of the fleet names.
LONG_WORDS = {SERVER: '[data-block="server"] .chip .c', BACKUP: "#lg-server option", RESTORE: ".rp-obj", FLEET: "#triage .tcard .tbody p"}
LONG_WORDS_ASK = """all("details").forEach(fold => { fold.open = true; }); await still();
const el = all(%r).at(-1); el.textContent = "RTO not measured whole: 1 of 7 databases back in 14 min, \\\\\\\\files.example.com\\\\SysVol\\\\files.example.com\\\\Policies\\\\{00000000-1111-2222-3333-444444444444}\\\\gpt.ini"; if (el.matches("option")) el.selected = true;
await still(); return root.scrollWidth - root.clientWidth;"""

SLA_NOW = """({systems: all("section.sys").filter(seen).map(s => s.dataset.system), rows: all("table.matrix tbody tr[data-inst]").filter(seen).map(r => r.dataset.inst),
  said: words(one("#f-count"))})"""
SLA_ASK = f"""const now = () => {SLA_NOW}, back = () => {{ pick(one("#f-system"), ""); pick(one("#f-engine"), ""); pick(one("#f-show"), "all"); pick(one("#f-find"), ""); }};
const said = {{opened: now(), offered: [...one("#f-system").options].map(o => o.textContent)}};
const try_ = (what, css, value) => {{ pick(one(css), value); said[what] = now(); back(); }};
try_("system", "#f-system", [...one("#f-system").options].find(o => o.textContent === "Files").value);
try_("engine", "#f-engine", "postgresql");
try_("not passing", "#f-show", "notpassing");
try_("found", "#f-find", "0-2-20");
try_("nothing", "#f-find", "no such server");
said.back = now();
said.leads = all("#by-system tbody a").map(a => [words(a), !!document.getElementById(decodeURIComponent(a.hash.slice(1)))]);
return said;"""

BACKUP_ASK = """const fold = one("#backupFiles"), shown = css => all(css + " tr.bf-main").filter(seen).map(tr => [tr.dataset.db, tr.dataset.type]);
const said = {closed: shown("#bf-rows").length};
fold.open = true; await still();
said.files = shown("#bf-rows");
pick(all("#body .ffsel").find(s => s.dataset.key === "type"), "DIFF"); await still();
said.diffs = shown("#bf-rows"); said.count = words(one("#bf-count"));
one("#bf-rows tr.bf-main:not([hidden]) td").click(); await still();
said.detail = words(all("#bf-rows tr.more").find(seen)).slice(0, 4000);
const toggle = one("button.br-toggle"), of = () => all("tr[data-of]").filter(seen).map(tr => words(tr.querySelector(".br-name")).split(" ")[0]);
said.databases = [of()]; toggle.click(); said.databases.push(of()); said.told = toggle.getAttribute("aria-expanded"); toggle.click(); said.databases.push(of());
one("#logBackups").open = true;
said.before_logs = [...asked];
pick(one("#lg-server"), one("#lg-server").options[1].value);
await until(() => !/^Reading/.test(words(one("#lg-body")))); await still();
said.logs = shown("#lg-rows"); said.after_logs = asked.slice(said.before_logs.length); said.log_words = words(one("#lg-body")).slice(0, 200);
return said;"""
BACKUP_LOGS_ASK = """one("#logBackups").open = true; pick(one("#lg-server"), one("#lg-server").options[1].value);
await until(() => !/^Reading/.test(words(one("#lg-body")))); return {said: words(one("#lg-body")), files: all("#bf-rows tr.bf-main").length};"""

RESTORE_ASK = """return {cards: all(".rp-card").map(card => words(card.querySelector(".card-header")).split(" ")[0]), rows: all(".rp-row").map(row => ({
    name: words(row.querySelector(".rp-name")), days: row.querySelectorAll(".k-cal__day[aria-label]").length,
    coloured: [...row.querySelectorAll('.k-cal__day[data-k-level]:not([data-k-level="0"])')].map(d => [d.dataset.kLevel, String(pixel(getComputedStyle(d).backgroundColor)), d.getAttribute("aria-label")]),
    plain: String(pixel(getComputedStyle(row.querySelector('.k-cal__day[data-k-level="0"]')).backgroundColor))})),
  legend: all(".rp-legend tbody tr").map(tr => String(pixel(getComputedStyle(tr.querySelector(".k-cal__swatch")).backgroundColor))),
  restores: all("#restores tbody tr").map(words).filter(row => row.includes("DRILL")), drills: words(one("#drills"))};"""

INDEX_ASK = """return {rows: all('[data-block="servers"] tbody tr').map(tr => [words(tr.cells[0]), tr.querySelector("a").getAttribute("href"), words(tr.cells[1])]),
  age: words(one("[data-read-at]"))};"""
INDEX_ONE_ASK = """return {here: all(".picker .chip.on").map(words), others: all(".picker a.chip").map(a => [words(a), a.getAttribute("href")]), age: words(one("[data-read-at]")),
  drop: words(one('[data-block="drop_candidates"]')), every: all('[data-block="all_indexes"] tbody tr').map(tr => words(tr.cells[0]))};"""

#: The web host answers, and the file is not there.
GONE = '<script>window.fetch = async url => { __look.asked.push(String(url)); return new Response("", {status: 404}); };</script>'

LOOKS = [
    *(Look(f"whole {name}", name, WHOLE_ASK) for name in PAGES),
    *(Look(f"fresh {name}", name, WHOLE_ASK, of="fresh") for name in FRESH),
    Look("fleet", FLEET, FLEET_ASK),
    Look("servers", SERVER, SERVER_ASK),
    *(Look(f"server {server}", server_report.page_href(server), ONE_SERVER_ASK) for server in ENGINES),
    Look("server gone", server_report.page_href(PG), ONE_SERVER_ASK, before=GONE),
    Look("long name on a phone", SERVER, LONG_NAME_ASK, size=PHONE),
    *(Look(f"long words {name}", name, LONG_WORDS_ASK % words, size=PHONE) for name, words in LONG_WORDS.items()),
    Look("sla", SLA, SLA_ASK),
    Look("sla of one system", f"{SLA}?system=Files", f"return {SLA_NOW};"),
    Look("backup", BACKUP, BACKUP_ASK),
    Look("backup logs gone", BACKUP, BACKUP_LOGS_ASK, before=GONE),
    Look("restore", RESTORE, RESTORE_ASK),
    Look("index", INDEX, INDEX_ASK),
    Look("index of one server", DETAIL, INDEX_ONE_ASK),
    Look("index of a past day", f"{DETAIL}?date=20261201", INDEX_ONE_ASK),
]
ANSWERS = Answers(LOOKS)


@pytest.fixture
def folders(tmp_path_factory, monkeypatch):
    return published(tmp_path_factory, monkeypatch)


@pytest.fixture
def seen(folders, tmp_path_factory):
    return ANSWERS.ask(folders.root, tmp_path_factory.mktemp("browser"))


# ------------------------------------------------------------------------------- every page, whole
@needs_browser
@each_page
def test_a_page_runs_to_its_end_without_an_error(seen, name):
    assert seen.wrong(f"whole {name}") == []


@needs_browser
@each_page
def test_what_a_page_drew_is_its_declared_blocks_in_their_order(seen, name):
    """After its script: the server page declares three blocks in its markup and draws the others."""
    look = seen(f"whole {name}")
    declared = report_blocks.codes(CODES[name])
    always = {block.code for block in report_blocks.of(CODES[name]) if block.when == report_blocks.ALWAYS}
    assert look["blocks"] == [code for code in declared if code in look["blocks"]]
    assert always <= set(look["blocks"]) and not always & set(look["empty"]), "each that is always there says something"


@needs_browser
@pytest.mark.parametrize(("which", "name"), [*(("whole", name) for name in PAGES), *(("fresh", name) for name in FRESH)])
def test_no_page_shows_a_word_of_its_program(seen, which, name):
    """A value that is not there is a dash or a sentence: never *undefined*, *NaN*, *None*, nor a place nobody filled."""
    text = seen(f"{which} {name}")["words"].replace(HOSTILE, "")
    assert re.findall(r"\bundefined\b|\bNaN\b|\bNone\b|\bnull\b|\[object \w+\]|\$\{[^}]*\}|__[A-Z][A-Z_]+__", text) == []


@needs_browser
@each_page
def test_a_page_asks_the_node_for_its_own_data_alone_and_nobody_else_for_anything(seen, name):
    look = seen(f"whole {name}")
    assert look["elsewhere"] == []
    assert [url.split("?")[0] for url in look["asked"]] == ([series_of(SQL)] if name == SERVER else [])


@needs_browser
@pytest.mark.parametrize(("name", "width"), [(name, width) for name in PAGES for width in WIDTHS if (name, width) != (SERVER, PHONE[0])])
def test_no_page_is_wider_than_its_window(seen, name, width):
    assert seen(f"whole {name}")["widths"][str(width)] == 0


@needs_browser
def test_the_server_page_is_no_wider_than_a_phone(seen):
    """Its verdict stood in two columns however narrow the window was, and its figures reached 433 px."""
    assert seen(f"whole {SERVER}")["widths"][str(PHONE[0])] == 0


@needs_browser
def test_a_server_with_a_long_name_makes_the_page_of_a_phone_no_wider(seen):
    assert seen("long name on a phone") == {"31": 0, "77": 0}


@needs_browser
@pytest.mark.parametrize("name", list(LONG_WORDS))
def test_long_words_break_on_a_phone_and_make_no_page_wider(seen, name):
    """Half of an estate's server pages, its restores and its backups were wider than a phone, and those of made-up servers were not."""
    assert seen(f"long words {name}") == 0


@needs_browser
@each_page
def test_a_database_whose_name_is_markup_runs_on_no_page(seen, name):
    assert seen(f"whole {name}")["ran"] == 0


@needs_browser
@pytest.mark.parametrize("name", FRESH)
def test_a_page_of_a_node_that_has_collected_nothing_opens_whole(seen, name):
    """The first hour of every install: three servers registered and not a row of them."""
    look = seen(f"fresh {name}")
    assert seen.wrong(f"fresh {name}") == [] and "Loading" not in look["words"]
    assert look["blocks"][0] == "title" and len(look["blocks"]) > 1 and look["widths"]["1366"] == 0


# ------------------------------------------------------------------------------- fleet inventory
@needs_browser
def test_the_fleet_has_a_row_a_server_that_opens_that_servers_own_page(seen):
    rows = {row["server"]: row["leads"] for row in seen("fleet")["rows"]}
    assert rows == {server: server_report.page_href(server) for server in ENGINES}
    assert {server: seen(f"server {server}")["title"] for server in ENGINES} == {server: server for server in ENGINES}


@needs_browser
def test_the_fleets_tiles_count_its_rows(seen):
    look = seen("fleet")
    states = [row["status"] for row in look["rows"]]
    assert look["tiles"]["servers in scope"] == str(len(states)) == "3"
    for tile, word in (("critical", "Critical"), ("warnings", "Warning"), ("unreachable / no data", "No data")):
        assert look["tiles"][tile] == str(sum(state.startswith(word) for state in states)), tile


@needs_browser
def test_the_fleets_findings_stand_worst_first(seen):
    levels = seen("fleet")["cards"]
    assert levels and -1 not in levels and levels == sorted(levels)


@needs_browser
def test_a_list_of_the_fleet_with_nothing_in_it_is_not_shown(seen):
    look = seen("fleet")
    assert look["refused"] is False, "no address was refused"
    shown, rows, head = look["over"]
    assert shown == (rows > 0) and (not shown or "last 24 h" in head), "one that has rows says how far back it looks"


@needs_browser
def test_a_server_that_restarted_is_told_on_the_fleets_page(seen):
    assert "1 server restarted cleanly, as asked, in the last 24 h" in seen("fleet")["restarts"]


# ------------------------------------------------------------------------------- server metrics
@needs_browser
def test_the_server_page_offers_every_server_under_its_engine_and_opens_the_first(seen):
    look = seen("servers")
    assert [one.lower() for one in look["sections"]] == ["sql server1", "postgresql1", "host only1"], "each with how many it has"
    assert look["pages"]["opened"]["title"] == SQL and list(look["pages"])[1:] == [SQL, PG, HOST]


@needs_browser
@pytest.mark.parametrize("server", list(ENGINES))
def test_a_server_pressed_is_the_one_the_page_shows_and_its_address_names(seen, server):
    page = seen("servers")["pages"][server]
    assert (page["title"], page["on"]) == (server, [server]) and page["blocks"] >= 10
    assert page["address"] == "?" + server_report.page_href(server).split("?")[1]


@needs_browser
@pytest.mark.parametrize("server", list(ENGINES))
def test_the_address_of_a_server_opens_it_with_its_charts(seen, server):
    page = seen(f"server {server}")
    assert page["title"] == server and page["on"] == [server]
    assert page["charts"] >= 2, "its processor and its memory over the window"


@needs_browser
def test_a_restart_is_on_the_page_of_the_server_that_restarted_alone(seen):
    pages = seen("servers")["pages"]
    assert "restarted cleanly" in pages[SQL]["restart"]
    assert pages[PG]["restart"] == pages[HOST]["restart"] == ""


@needs_browser
def test_a_database_whose_name_is_markup_is_shown_by_its_name(seen):
    assert HOSTILE in seen(f"server {SQL}")["databases"]


@needs_browser
def test_every_fold_of_the_server_page_opens_without_an_error(seen):
    assert seen("servers")["folds"] >= 4 and seen.wrong("servers") == []


@needs_browser
def test_a_server_whose_data_is_not_there_says_which_file_and_keeps_the_menu(seen):
    look = seen("server gone")
    assert look["body"].startswith(f"Could not load {series_of(PG)} (HTTP 404).")
    assert look["title"] == PG and look["frame"] == [len(report_pages.in_the_menu()), True]


# ------------------------------------------------------------------------------- SLA
@needs_browser
def test_the_sla_page_opens_on_every_system_and_offers_each(seen):
    look = seen("sla")
    assert look["opened"] == {"systems": look["opened"]["systems"], "rows": [SQL, PG, HOST], "said": ""} and len(look["opened"]["systems"]) == 2
    assert look["offered"] == ["Every system", "ERP", "Files"]


@needs_browser
@pytest.mark.parametrize(("filtered", "rows", "said"), [
    ("system", [HOST], "1 system(s), 1 instance(s) shown"), ("engine", [PG], "1 system(s), 1 instance(s) shown"),
    ("not passing", [SQL, HOST], "2 system(s), 2 instance(s) shown"), ("found", [PG], "1 system(s), 1 instance(s) shown"),
    ("nothing", [], "0 system(s), 0 instance(s) shown")])
def test_a_filter_of_the_sla_page_leaves_what_it_names_and_counts_it(seen, filtered, rows, said):
    look = seen("sla")[filtered]
    assert (look["rows"], look["said"]) == (rows, said)


@needs_browser
def test_the_sla_page_is_whole_again_when_its_filters_are_taken_off(seen):
    assert seen("sla")["back"] == seen("sla")["opened"]


@needs_browser
def test_a_system_of_the_table_leads_to_its_own_part_of_the_page(seen):
    assert seen("sla")["leads"] == [["ERP", True], ["Files", True]]


@needs_browser
def test_the_address_of_a_system_opens_the_sla_page_on_it(seen):
    assert seen("sla of one system")["rows"] == [HOST]


# ------------------------------------------------------------------------------- backups
@needs_browser
def test_the_backup_files_are_folded_and_every_one_is_there_when_they_are_opened(seen):
    look = seen("backup")
    assert look["closed"] == 0
    assert sorted(map(tuple, look["files"])) == [("HR", "DIFF"), ("HR", "FULL"), ("SALES", "DIFF"), ("SALES", "FULL")], "and no log among them"


@needs_browser
def test_a_filter_of_the_backup_files_leaves_its_kind_and_counts_it(seen):
    look = seen("backup")
    assert sorted(map(tuple, look["diffs"])) == [("HR", "DIFF"), ("SALES", "DIFF")] and look["count"] == "2"


@needs_browser
def test_a_backup_file_pressed_says_its_checksum_and_where_it_was_written(seen):
    detail = seen("backup")["detail"]
    assert "a" * 64 in detail.replace(" ", "") and "D:\\SQLBK\\" in detail


@needs_browser
def test_an_instances_databases_are_listed_when_it_is_pressed_and_put_away_again(seen):
    look = seen("backup")
    assert look["databases"] == [[], ["HR", "SALES"], []] and look["told"] == "true"


@needs_browser
def test_a_servers_log_backups_are_read_when_it_is_chosen_and_not_before(seen):
    look = seen("backup")
    assert look["before_logs"] == [] and len(look["after_logs"]) == 1 and look["after_logs"][0].startswith("backup-restore-logs_")
    assert sorted(map(tuple, look["logs"])) == [("HR", "LOG"), ("SALES", "LOG")], look["log_words"]


@needs_browser
def test_a_log_list_that_is_not_there_is_said_and_the_other_files_stay(seen):
    look = seen("backup logs gone")
    assert "could not read backup-restore-logs_" in look["said"] and "HTTP 404" in look["said"] and look["files"] == 4


def test_a_node_with_no_backup_says_so_on_both_pages(folders):
    assert "No backup is read or held of any server yet." in read(folders.fresh, BACKUP)
    assert "The catalog holds no backup yet." in read(folders.fresh, RESTORE)


# ------------------------------------------------------------------------------- restores
@needs_browser
def test_each_database_backed_up_has_a_calendar_of_a_month_or_more(seen):
    look = seen("restore")
    assert look["cards"] == [SQL] and [row["name"].split(" ")[0] for row in look["rows"]] == ["HR", "SALES"]
    assert all(row["days"] >= 30 for row in look["rows"])


@needs_browser
def test_a_day_with_a_backup_has_a_colour_of_the_legend_and_says_what_it_holds(seen):
    look = seen("restore")
    for row in look["rows"]:
        assert row["coloured"], row["name"]
        for _level, colour, says in row["coloured"]:
            assert colour != row["plain"] and colour in look["legend"] and not says.startswith("No full or diff"), says
    assert len(set(look["legend"])) == len(look["legend"]) >= 7, "no two of its colours are one"


@needs_browser
def test_a_restore_that_ran_is_listed_with_where_from_and_onto(seen):
    [row] = seen("restore")["restores"]
    assert SQL in row and "ACME-LAB" in row and "done" in row


def test_the_old_address_of_the_two_pages_leads_to_both(folders):
    page = read(folders.open, "backup-restore.html")
    assert "http-equiv='refresh' content='0; url=backup.html'" in page
    assert re.findall(r"<a href='([^']+)'", page) == [BACKUP, RESTORE]


# ------------------------------------------------------------------------------- index usage
@needs_browser
def test_the_index_list_has_a_row_a_server_read_that_opens_its_page(folders, seen):
    rows = seen("index")["rows"]
    assert [(server, page) for server, page, _engine in rows] == [(server, index_report.html_file_name(server)) for server in (SQL, PG)]
    assert all((folders.open / page).is_file() for _server, page, _engine in rows)


@needs_browser
def test_an_index_page_says_its_age_by_the_readers_clock(seen):
    assert seen("index")["age"] == seen("index of one server")["age"] == "read less than an hour ago"


@needs_browser
def test_a_past_days_index_page_says_no_age_and_keeps_its_day_from_server_to_server(seen):
    look = seen("index of a past day")
    assert look["age"] == "" and look["others"] == [[PG, index_report.html_file_name(PG) + "?date=20261201"]]


@needs_browser
def test_a_servers_index_page_names_itself_and_leads_to_the_others(seen):
    look = seen("index of one server")
    assert look["here"] == [SQL] and look["others"] == [[PG, index_report.html_file_name(PG)]]


@needs_browser
def test_an_index_nobody_reads_is_a_candidate_and_every_index_is_listed(seen):
    look = seen("index of one server")
    assert "IX_never_read" in look["drop"] and "IX_used" not in look["drop"]
    assert look["every"] == ["APP.dbo.Orders.IX_never_read", "APP.dbo.Orders.IX_used"]
