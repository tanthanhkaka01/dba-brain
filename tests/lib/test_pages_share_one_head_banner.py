"""Every page dbabrain publishes leads with the same head, and says when it was measured.

Since 2.1 (1.523) that head is dbabrain.dev's kit app frame: a side menu of the report pages, a top bar with the
page's title, scope, snapshot and theme switch (the operator, 2026-12-09: *use the whole kit*). One page, two places:
``<!-- kit:header -->`` stays a comment on a node and becomes the family header on dbabrain.dev.

Asked for on 2026-09-10 by someone reading `index-usage_<server>.html`, which opened straight on a
server picker: no title, no machine name, and **no stamp**. "How old is this page" is the first
question anyone asks of a generated report, and three of the four page families answered it in three
different wordings while the fourth did not answer it at all.

Two properties are load-bearing rather than cosmetic, and both were learned the same week:

* the stamp is **passed in**, already rendered through `dbabrain.lib.timezone`, so a page rebuilt for
  a past day says that day and every reader sees the same hour rather than their own browser's;
* every link is **relative** and only to a page that exists — an absolute one goes stale the moment
  the estate moves, and a link to a report that was never generated is a 404 with a label on it.
"""

from __future__ import annotations

from conftest import whole

from dbabrain.lib import page_banner


def test_the_banner_names_the_product_the_page_and_the_machine():
    markup = page_banner.render(title="Index Usage", scope="ACME-192-0-2-115")
    assert "DBA Brain" in markup
    assert "Index Usage" in markup
    assert "ACME-192-0-2-115" in markup


def test_the_stamp_is_rendered_the_way_the_operator_asked_for_it():
    markup = page_banner.render(title="Index Usage", snapshot_at="2026-09-10 10:57:00 +07")
    assert "snapshot 2026-09-10 10:57:00 +07" in markup


def test_a_page_with_no_honest_stamp_prints_none_rather_than_claiming_one():
    # "unknown" or an empty "snapshot" label would both imply the page knows something it does not.
    assert "snapshot" not in page_banner.render(title="Index Usage")


def test_the_banner_never_reads_a_clock_of_its_own():
    # Two calls a day apart must produce identical markup for identical arguments: the page is
    # rebuilt for past days by the backfill, and a self-read clock would stamp it with today.
    first = page_banner.render(title="X", snapshot_at="2026-01-01 00:00:00 +07")
    second = page_banner.render(title="X", snapshot_at="2026-01-01 00:00:00 +07")
    assert first == second


def test_every_sibling_link_is_relative_so_it_follows_whatever_host_served_the_page():
    markup = page_banner.render(title="Index Usage")
    assert "http://" not in markup and "https://" not in markup


def test_the_page_shown_is_the_one_entry_marked_current_in_the_menu():
    markup = page_banner.render(title="SLA / SLO compliance", here="sla.html")
    assert 'href="sla.html" aria-current="page"' in markup
    assert markup.count('aria-current="page"') == 1


def test_only_the_pages_that_exist_are_offered():
    present = page_banner.siblings_present(lambda name: name == "sla.html")
    assert present == (("SLA", "sla.html"),)
    markup = page_banner.render(title="Reports", links=present)
    assert 'href="database-inventory.html"' not in markup
    assert 'href="sla.html"' in markup


def test_a_report_root_holding_nothing_yet_gets_a_banner_with_no_links():
    markup = page_banner.render(title="Reports", links=page_banner.siblings_present(lambda _: False))
    assert "DBA Brain" in markup
    assert "<a " not in markup, "not even the brand: with no index.html it would open a 404"


def test_a_title_carrying_markup_cannot_break_out_of_the_banner():
    markup = page_banner.render(title='<script>x</script>', scope='" onmouseover="x')
    assert "<script>x" not in markup and "&lt;script&gt;x" in markup
    assert 'onmouseover="x' not in markup


def test_the_top_bar_carries_the_kits_drawer_fold_and_theme_switches():
    """The kit's frame controls, wired by its kit.js (inlined, ``lib.page_frame``): the menu as a drawer on a
    phone, folded to its icons on a wide screen, light or dark - the reader's choice kept in this browser under
    the family's one key, ``theme``, as on every page of dbabrain.dev."""
    markup = page_banner.render(title="Backup & restore")
    for control in ("data-k-side-open", "data-k-side-fold", "data-theme-toggle"):
        assert control in markup
    assert '<use href="#moon">' in markup and '<use href="#sun">' in markup


def test_the_banner_leads_with_the_products_mark_and_nothing_about_its_author():
    """The head is the product's, as on dbabrain.dev - the mark and the name - and carries no
    contact, repository or author link (the operator, 2026-10-30)."""
    markup = page_banner.render(title="Backup & restore")
    assert "dbo-mark" in markup and "DBA Brain" in markup
    for word in ("github", "mailto:", "@gmail", "Contact"):
        assert word not in markup


def test_the_index_usage_page_carries_the_banner_with_its_own_snapshot(tmp_path):
    from dbabrain.reports.index_report import write_index_report_html

    entry = {"server_id": "ACME-192-0-2-115", "collected_at": "2026-09-10T03:57:00Z"}
    path = write_index_report_html(entry, "Index Inventory Report\n", tmp_path)
    page = path.read_text(encoding="utf-8")

    _wears_the_frame(page, here=None)
    assert "DBA Brain" in page
    assert "ACME-192-0-2-115" in page
    assert "snapshot 2026-09-10" in page


def test_the_index_usage_page_offers_only_reports_that_exist_beside_it(tmp_path):
    from dbabrain.reports.index_report import write_index_report_html

    entry = {"server_id": "ACME-192-0-2-115", "collected_at": "2026-09-10T03:57:00Z"}
    page = write_index_report_html(entry, "x\n", tmp_path).read_text(encoding="utf-8")
    assert 'href="sla.html"' not in page

    (tmp_path / "sla.html").write_text("x", encoding="utf-8")
    page = write_index_report_html(entry, "x\n", tmp_path).read_text(encoding="utf-8")
    assert 'href="sla.html"' in page


def test_the_sla_page_carries_the_same_banner(tmp_path):
    from tests.sla.test_sla_publish import _result, _summary

    from dbabrain.sla.publish import render_html

    summary = _summary([_result("SS_AVAIL", "PASSED", 99.9, 99.0, 0.9)],
                       status="PASSED", passed=1, at_risk=0, failed=0, no_data=0)
    page = render_html(summary, recent_runs=[], report_dir=tmp_path)
    _wears_the_frame(page, here=None)
    assert "DBA Brain" in page


def test_the_landing_page_is_the_overview_of_the_menu(tmp_path):
    from dbabrain.sla.publish import render_index_html

    (tmp_path / "index.html").write_text("x", encoding="utf-8")
    page = render_index_html(None, directory=tmp_path)
    _wears_the_frame(page, here="index.html")


def _wears_the_frame(page: str, *, here: str | None) -> None:
    """One family header's place, one frame, the page's own menu entry current, its icons and kit.js inline,
    nothing fetched from anywhere - every page family checks itself through this."""
    import re

    from dbabrain.lib import page_frame

    assert page.count("<!-- kit:header -->") == 1
    assert page.count('<div class="k-app">') == 1 and page.count('<main id="main" class="k-app__body">') == 1
    assert "<!--dbo:" not in page, "every frame part was moved into the frame"
    assert page.count(page_frame.SCRIPT_MARK) == 1 and page_frame.THEME_SYNC in page
    if here:
        assert f'href="{here}" aria-current="page"' in page
    without_kit_js = re.sub(r"<script>" + re.escape(page_frame.SCRIPT_MARK) + r".*?</script>", "", page, flags=re.S)
    used = set(re.findall(r'<use href="#([a-z0-9-]+)"', without_kit_js))
    assert used and all(f'<symbol id="{name}"' in page for name in used), "an icon with no symbol draws nothing"
    # A page fetches nothing: no address in an attribute (kit.js's own text names the video host it never uses here).
    assert not re.findall(r'(?:src|href)="(?:https?:)?//', without_kit_js)
    # The frame's few rules travel with it.
    assert ".k-topbar .dbo-stamp{" in page


def test_no_page_leads_with_one_estate_s_company_name():
    """The inventory template carried `ORG1 / TRX` as literal markup, and the server template drew
    its eyebrow from the estate's own `company` field. Both said an operator's organisation on a
    page whose product is DBA Brain — one of them compiled into a file that ships. The banner is
    the only branding line now, and it is the product's.
    """
    from pathlib import Path

    templates = Path("dbabrain/reports/templates")
    for name in ("inventory_report.html", "server_report.html"):
        markup = (templates / name).read_text(encoding="utf-8")
        assert "ORG1" not in markup, name
        assert "TRX" not in markup, name
        assert "__COMPANY__" not in markup, name
        assert "__PAGE_BANNER__" in markup, name


def test_the_head_offers_the_index_report_when_the_root_holds_one():
    """An estate published 14 index reports a night and no page linked to any of them.

    `SIBLING_PAGES` cannot carry this one: there is a page per server and its file name is a
    `server_id`, which is exactly what a shipped constant must never hold. So the href is the
    caller's and only the label lives in this module - and the choice of *which* index page is one
    rule in one place, because every index page carries a picker over all the others.
    """
    root = {"database-inventory.html", "server-metrics.html", "sla.html",
            "index-usage_acme-192-0-2-9.html", "index-usage_acme-192-0-2-1.html"}

    entry = page_banner.pick_index_usage(root)
    links = page_banner.siblings_present(lambda name: name in root, index_usage=entry)

    # Sorted, so the same root offers the same page every run instead of shuffling the link.
    assert entry == "index-usage_acme-192-0-2-1.html"
    assert links[-1] == ("Index usage", entry)
    assert [label for label, _ in links[:-1]] == ["Fleet inventory", "Server metrics", "SLA"]


def test_no_index_report_means_no_index_link_rather_than_a_404():
    root = {"database-inventory.html"}

    assert page_banner.pick_index_usage(root) == ""
    assert page_banner.siblings_present(lambda name: name in root, index_usage="") == (
        ("Fleet inventory", "database-inventory.html"),)
    # ...and a name that is not in the root is refused even when the caller offers it.
    assert page_banner.siblings_present(
        lambda name: name in root, index_usage="index-usage_gone.html") == (
        ("Fleet inventory", "database-inventory.html"),)


def test_the_console_is_offered_at_the_menus_foot_only_when_given():
    """A node whose web host serves the pages offers its console (``data_sources.console_href``); a page without
    one - and the showcase, which drops it - offers no link that would 404."""
    assert "dbo-console" not in page_banner.render(title="SLA")
    markup = page_banner.render(title="SLA", console="../console/")
    foot = markup[markup.index('class="k-side__foot"'):]
    assert '<a class="dbo-console" href="../console/">' in foot


def test_the_console_link_follows_this_nodes_web_host(tmp_path):
    import json

    from dbabrain.lib import data_sources

    assert data_sources.console_href(tmp_path) == "", "no web host command: no console"
    # A whole record (P4): the reader leaves out a web host command that states only these three.
    (tmp_path / "app_commands.json").write_text(json.dumps({"app_commands": [whole("app_command", {
        "app_command_id": "APP-WEBHOST", "app_code": "APP-WEBHOST", "active": True,
        "command_text": "python -m dbabrain.webhost.cli serve --port 8080 --mount report_dba"})]}), encoding="utf-8")
    (tmp_path / "webhost_config.json").write_text(json.dumps({"web": {"mount": "console"}}), encoding="utf-8")
    assert data_sources.console_href(tmp_path) == "../console/"


def test_the_showcase_drops_the_nodes_console_link():
    from dbabrain.common import showcase

    markup = page_banner.render(title="SLA", console="../console/")
    assert "dbo-console" not in showcase.CONSOLE_LINK.sub("", markup)
    assert "k-side__foot" in showcase.CONSOLE_LINK.sub("", markup)


def test_the_showcase_drops_the_build_that_wrote_the_page_and_keeps_the_kit():
    from dbabrain.common import showcase
    from dbabrain.lib.version import __version__

    markup = showcase.BUILD_STAMP.sub("", page_banner.render(title="SLA", console="../console/"))
    assert f"dbabrain {__version__}" not in markup
    assert "data-k-kit-version" in markup


def test_every_page_says_which_dbabrain_wrote_it_and_which_kit_it_wears():
    """The operator, 2026-12-03: *why does this report not show the version, and the kit's too?* The
    kit's own pages print both; a page that says neither cannot be matched to a release or a kit."""
    from dbabrain.lib.page_kit import site_kit_version
    from dbabrain.lib.version import __version__

    with_stamp = page_banner.render(title="Restores", snapshot_at="2026-12-03 13:48:20 +07")
    without = page_banner.render(title="Restores")

    for markup in (with_stamp, without):
        assert f"<span>dbabrain {__version__}</span>" in markup, "at the menu's foot, as the kit's pages say theirs"
        assert f"<span data-k-kit-version>kit {site_kit_version()}</span>" in markup
    assert page_banner.snapshot_stamp(with_stamp) == "2026-12-03 13:48:20 +07", "the stamp still reads back"
