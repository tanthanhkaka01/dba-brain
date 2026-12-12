"""Every report page prints (or saves as a PDF) in its own colours, and saves itself as a picture (2.1, 1.563).

The operator, 2026-12-11: the inventory page had a *Print / Save as PDF* button and the restore page none - put
print and a picture in the shared header, as the engine viewer has, fixed at the root in dbabrain.dev's kit; and
a page printed with ``window.print()`` loses its coloured blocks (a browser prints no backgrounds by default).
The behaviour is the kit's (1.18.0, 1.19.2: ``[data-k-print]``, ``[data-k-capture]``, ``print-color-adjust`` on an app
page), copied here whole; the header that offers it on every page is ``lib.page_banner``'s.
"""

from __future__ import annotations

from dbabrain.lib import page_banner, page_frame, page_kit

KIT_JS = (page_kit.SITE_KIT_DIR / "kit.js").read_text(encoding="utf-8")
KIT_CSS = (page_kit.SITE_KIT_DIR / "kit.css").read_text(encoding="utf-8")


def _page() -> str:
    return page_kit.inline("<html><head><meta charset='utf-8'><title>Restores</title></head><body>"
                           + page_banner.render(title="Restores", here="restore.html")
                           + "<div class='container-xl'><span class='badge bg-red'>CRITICAL</span></div></body></html>")


def test_every_pages_top_bar_offers_print_and_a_picture_with_their_icons():
    top = page_banner.render(title="Backups", here="backup.html")
    bar = top[top.index("<!--dbo:top-->"):top.index("<!--/dbo:top-->")]
    assert 'data-k-print aria-label="Print or save as PDF"' in bar
    assert 'data-k-capture aria-label="Save the page as a picture"' in bar
    page = _page()
    assert page_frame.symbol("printer") and page_frame.symbol("camera")
    assert '<symbol id="printer"' in page and '<symbol id="camera"' in page


def test_a_printed_page_keeps_its_colours_and_prints_light():
    assert "@media print { .k-app { -webkit-print-color-adjust: exact; print-color-adjust: exact; } }" in KIT_CSS
    assert "print-color-adjust:exact" in page_kit.stylesheet(_page()).replace(" ", "")
    printing = KIT_JS[KIT_JS.index("addEventListener('beforeprint'"):KIT_JS.index("addEventListener('afterprint'")]
    assert "root.setAttribute('data-theme', 'light')" in printing
    assert "document.querySelectorAll('[data-k-print]')" in KIT_JS and "print()" in KIT_JS


def test_a_folded_section_stays_folded_on_paper():
    # The operator, 2026-12-11, on the restore page: what was folded on the screen came out on paper (kit 1.18.0
    # opened every <details> for the print dialog); kit 1.19.2 prints each as the reader left it (1.567).
    printing = KIT_JS[KIT_JS.index("addEventListener('beforeprint'"):KIT_JS.index("addEventListener('afterprint'")]
    assert "details" not in printing.replace("<details>", "")
    kit = (page_kit.SITE_KIT_DIR / "VERSION").read_text(encoding="utf-8").strip()
    assert tuple(int(part) for part in kit.split(".")) >= (1, 19, 2), kit


def test_the_picture_is_the_page_drawn_by_the_browser_named_in_the_readers_clock():
    capture = KIT_JS[KIT_JS.index("const capture = async"):KIT_JS.index("document.querySelectorAll('[data-k-capture]')")]
    # A data: URL: a blob: one taints the canvas in Chromium and toBlob then throws.
    assert "'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg)" in capture
    assert "<foreignObject" in capture and "querySelectorAll('canvas')" in capture
    assert "toISOString" not in capture and "now.getHours()" in capture
    assert "CAPTURE_SIDE" in capture and "'_top-' + height + '-of-' + full + 'px'" in capture
    failed = KIT_JS[KIT_JS.index("document.querySelectorAll('[data-k-capture]')"):]
    assert "Print / Save as PDF keeps the whole page." in failed[:1200]


def test_a_printed_report_is_a4_landscape_and_its_wide_tables_wrap_inside_the_paper():
    # The operator, 2026-12-11: the restore page "cannot print" - in portrait its wide tables sat in overflow:auto
    # boxes and the paper held their left half only (1.565).
    css = page_banner.CSS.replace(" ", "")
    assert "@page{size:A4landscape;margin:10mm}" in css
    printing = css[css.index("@page"):]
    assert ".k-app.table-responsive{overflow:visible!important}" in printing
    assert ".k-appth,.k-apptd{white-space:normal!important;overflow-wrap:anywhere}" in printing
