"""The report pages wear dbabrain.dev's site kit around Tabler, and the backups page is grouped by
instance (2.0.0).

The operator, 2026-12-03: *the reports use the old kit - use the new one* - and, of the backup &
restore page, *too hard to read: group by instance, then list the databases; one row per database is
too noisy*. The kit is copied, never edited here, so what is held is that the page carries it in the
kit's own order, at the version it was copied at, still fetching nothing; and that a busy instance is
one row until asked for its databases.
"""

from __future__ import annotations

import re

from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import page_banner, page_frame, page_kit
from dbabrain.reports import backup_catalog_sections, backup_restore_report

PAGE = '<html><body><div class="card"><table class="table"></table></div></body></html>'


def test_a_page_carries_the_kit_then_tabler_then_the_kits_mapping_of_tablers_tokens():
    css = page_kit.stylesheet(PAGE)
    version = page_kit.site_kit_version()
    kit = css.index(f"/* dbabrain.dev site kit {version} - kit.css */")
    tabler = css.index("Tabler v1.6.1")
    mapping = css.index(f"/* dbabrain.dev site kit {version} - bs/kit-bs.css */")
    assert kit < tabler < mapping, "kit.css, then Tabler, then kit-bs.css - the kit's own order"
    assert version == (page_kit.SITE_KIT_DIR / "VERSION").read_text(encoding="utf-8").strip()


def test_the_kits_fonts_are_inlined_and_only_the_ones_carried():
    css = page_kit.stylesheet(PAGE)
    assert "url(fonts/" not in css and "_kit/" not in css, "a page fetches nothing"
    assert "Noto Serif" not in css, "a face whose file is not carried is left out, not left broken"
    faces = re.findall(r"@font-face\{[^}]*\}", css)
    assert faces and all("url(data:font/woff2;base64," in face for face in faces)


def test_the_calendar_comes_with_the_page_that_uses_it_only():
    assert ".k-cal__day" not in page_kit.stylesheet(PAGE)
    assert ".k-cal__day" in page_kit.stylesheet(PAGE + '<div class="k-cal"><span class="k-cal__day"></span></div>')


def test_a_short_calendars_day_opens_its_text_to_the_right():
    """The operator, 2026-12-09: on restore.html a day's text was cut off at the left of the screen. The
    restore calendars are five weeks, so each day was in the kit's last eight weeks too and opened left;
    kit 1.17.2 opens a day to the left only with twenty weeks before it."""
    css = page_kit.stylesheet(PAGE + '<div class="k-cal"><span class="k-cal__day"></span></div>')
    assert ":nth-last-child(-n+56):nth-child(n+141)[aria-label]:hover::after" in css
    assert ".k-cal__day:nth-last-child(-n+56)[aria-label]:hover::after" not in css, "the old rule opened every short one left"


def test_a_days_text_is_placed_clear_of_the_parts_of_the_page_over_it():
    """The operator, 2026-12-16: on restore.html a day's text ran under the side menu - *it is a part of the page
    that covers it, not the screen; think of top, bottom, left and right*. Kit 1.22.0's kit.js places the text
    where nothing fixed or sticky lies over it, above the day or below it; the page carries that script, and the
    rule that opens it below survives the stylesheet's filter."""
    page = page_kit.inline("<html><head><meta charset='utf-8'></head><body>"
                           + page_banner.render(title="Restores", here="restore.html") + PAGE[12:-14]
                           + '<div class="k-cal"><span class="k-cal__day" aria-label="a day"></span></div></body></html>')
    assert "position === 'fixed' || position === 'sticky'" in page
    assert "data-k-tip=\"below\"" in page[page.index("<style>"):page.index("</style>")]


def test_the_kits_theme_drives_tablers_and_kit_js_comes_inline_with_the_frame():
    """2.1 (1.523): the kit's kit.js sets the theme (its ``data-theme``, the family's ``theme`` key); one small
    script keeps Tabler's ``data-bs-theme`` equal to it. kit.js runs inline - a page fetches nothing - and the
    stylesheet keeps the rules for the classes it sets at run time (the drawer open, its backdrop)."""
    page = page_kit.inline("<html><head><meta charset='utf-8'></head><body>"
                           + page_banner.render(title="Backups", here="backup.html") + PAGE[12:-14] + "</body></html>")
    assert 'r.setAttribute("data-bs-theme",r.getAttribute("data-theme")' in page_frame.THEME_SYNC
    assert page.index(page_frame.SCRIPT_MARK) < page.index(page_frame.THEME_SYNC) < page.index("</head>")
    assert "fetch(" not in page_frame.THEME_SYNC
    kit_rules = page[page.index("<style>"):page.index("</style>")]
    assert ".k-side.is-open" in kit_rules and ".k-side-backdrop" in kit_rules
    assert "data-bs-theme=dark" in kit_rules, "Tabler's dark tokens travel with the switch"


def _file(catalog, server, database, kind, at):
    catalog.record_backup_file(server_id=server, backup_id=f"{server}_{kind}", engine="sqlserver",
                               file_name=f"{database}_{kind}_{at[:10]}.bak", file_type=kind, database_name=database,
                               file_path=f"/b/{database}_{kind}.bak", verdict="ok", size_bytes=10,
                               checksum_after_backup="0" * 64, backup_ended_at=at)


def test_an_instance_is_one_row_and_its_databases_are_listed_on_request(tmp_path):
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    _file(catalog, "S1", "SALES", "FULL", "2026-12-01T01:00:00Z")
    _file(catalog, "S1", "HR", "FULL", "2026-11-20T01:00:00Z")
    _file(catalog, "S2", "ONLY", "FULL", "2026-12-01T01:00:00Z")

    records = {server.lower(): {"server_id": server} for server in ("S1", "S2")}
    instances = backup_catalog_sections.build_instances(catalog.coverage(), judged={}, proofs=[], records=records)
    html = backup_restore_report.render_backups(instances, retention=[], records=records, minutes=0)

    assert html.count("<tr class='br-inst'>") == 2
    assert 'data-group="bk-S1"' in html and "2 databases" in html
    assert len(re.findall(r"<tr class='br-db' data-of='bk-S1' hidden>", html)) == 2, "hidden until pressed"
    head = html[html.index("<b>S1</b>"):html.index("</tr>", html.index("<b>S1</b>"))]
    assert "2026-11-20" in head and "oldest: HR" in head, "the instance shows its stalest database"
    assert "data-of='bk-S2'" not in html, "one database is the instance's row itself"
    assert "aria-expanded" in backup_restore_report.GROUPED_JS and "row.hidden = !open" in backup_restore_report.GROUPED_JS
